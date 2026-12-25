"""RyanairProvider: Ryanair's unofficial website endpoints behind `FlightPriceProvider`.

- `get_daily_fares`: the fare calendar, the cheapest flight of each day with its price.
- `get_flights_for_day`: the timetable, every flight with times but no prices.
- `get_routes`: the booking widget's list of destinations from an airport.

For the cache, the fetch unit is a whole month for both the fare calendar and the
timetable: Ryanair answers one month per request either way.

Each endpoint has a saved real response in `tests/fixtures/ryanair/`.

Ryanair publishes no rate limit. Retries, backoff on HTTP 429 and the cooldown after
HTTP 403 (a block from Ryanair's CDN) are handled by `ProviderHttpClient` in
`providers/http.py`, shared with the other airlines.
"""

from __future__ import annotations

import asyncio
import calendar
from collections.abc import Callable
from datetime import date, datetime
from types import TracebackType
from typing import Self

import httpx

from flightsearch.domain import BASE_CURRENCY, Airport, Leg, Provider
from flightsearch.providers.base import Fetched, LookupKind, ProviderResponseError
from flightsearch.providers.http import (
    MAX_RETRY_AFTER_WAIT,
    ProviderHttpClient,
    retry_after_seconds,
    utc_now,
)
from flightsearch.providers.rate_limit import RateLimiter
from flightsearch.providers.ryanair.parsing import (
    parse_cheapest_per_day,
    parse_routes,
    parse_schedule,
)

__all__ = ["RyanairProvider", "month_bounds", "month_starts", "retry_after_seconds"]

BASE_URL = "https://www.ryanair.com"
CHEAPEST_PER_DAY_URL = BASE_URL + "/api/farfnd/v4/oneWayFares/{origin}/{destination}/cheapestPerDay"
SCHEDULE_URL = (
    BASE_URL + "/api/timtbl/3/schedules/{origin}/{destination}/years/{year}/months/{month}"
)
ROUTES_URL = BASE_URL + "/api/views/locate/searchWidget/routes/en/airport/{origin}"
HOME_AIRPORT = "DUB"  # always has routes, so a 404 for it means the endpoint has moved

# At most one request every 0.1 s: the owner's choice for personal use (2026-11-17),
# after a burst of 10 requests at this spacing went through without throttling.
# Revisit before any public deployment.
DEFAULT_REQUEST_INTERVAL = 0.1


def month_starts(date_from: date, date_to: date) -> list[date]:
    """The first day of every month that the inclusive range touches
    (We use these to search the Ryanair API using 1 request per month)."""
    if date_to < date_from:
        raise ValueError(
            f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
        )
    months: list[date] = []
    month = date_from.replace(day=1)
    while month <= date_to:
        months.append(month)
        if month.month == 12:
            month = month.replace(year=month.year + 1, month=1)
        else:
            month = month.replace(month=month.month + 1)
    return months


def month_bounds(date_from: date, date_to: date) -> tuple[date, date]:
    """From the first day of `date_from`'s month to the last day of `date_to`'s month."""
    if date_to < date_from:
        raise ValueError(
            f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
        )
    last_day = calendar.monthrange(date_to.year, date_to.month)[1]
    return date_from.replace(day=1), date_to.replace(day=last_day)


class RyanairProvider:
    """Fetches Ryanair's price calendars, one month per request.

    Pass in an `httpx.AsyncClient` to share connections (or to test with a mock);
    otherwise the provider creates its own and closes it in `aclose()`. It can also be
    used as an async context manager: `async with RyanairProvider() as ryanair: ...`.
    """

    provider = Provider.RYANAIR
    lists_every_flight = True
    quotes_requested_currency = True

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        rate_limiter: RateLimiter | None = None,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        max_retry_after_wait: float = MAX_RETRY_AFTER_WAIT,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._http = ProviderHttpClient(
            self.provider,
            client,
            rate_limiter=rate_limiter or RateLimiter(DEFAULT_REQUEST_INTERVAL),
            max_attempts=max_attempts,
            backoff_seconds=backoff_seconds,
            max_retry_after_wait=max_retry_after_wait,
            clock=clock,
            blocked_hint="probably blocked by Ryanair's CDN",
        )
        self._client = self._http.client
        self._routes_endpoint_works = False
        self._routes_check = asyncio.Lock()
        self._clock = clock

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = BASE_CURRENCY,
    ) -> list[Leg]:
        """The cheapest flight of each day departing between the dates, inclusive.

        A route Ryanair doesn't fly returns an empty list, not an error: the endpoint
        answers it the same way as a month with no flights.
        """
        url = CHEAPEST_PER_DAY_URL.format(origin=origin.iata, destination=destination.iata)
        legs: list[Leg] = []
        for month in month_starts(date_from, date_to):
            payload = await self._http.get_json(
                url, {"outboundMonthOfDate": month.isoformat(), "currency": currency}
            )
            parsed = parse_cheapest_per_day(
                payload, origin=origin, destination=destination, fetched_at=self._clock()
            )
            legs.extend(leg for leg in parsed if date_from <= leg.departure.date() <= date_to)
        return legs

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        """Every scheduled flight departing on `day`, as CHECK legs without prices.

        The timetable is fetched for the whole month and filtered to the day. A route
        Ryanair doesn't fly returns an empty list.
        """
        legs = await self._schedule(origin, destination, day, day)
        return [leg for leg in legs if leg.departure.date() == day]

    async def get_routes(self, origin: Airport) -> list[str]:
        """IATA codes of every airport Ryanair flies to directly from `origin`, sorted.

        Empty for an airport Ryanair doesn't serve. Ryanair answers those with the same
        HTTP 404 as an address that doesn't exist, so before the first one is believed,
        `_check_routes_endpoint` makes sure the endpoint hasn't moved.
        """
        url = ROUTES_URL.format(origin=origin.iata)
        response = await self._http.send("GET", url)
        if response.status_code == 404:
            await self._check_routes_endpoint()
            return []
        routes = parse_routes(self._http.decode_json(response, url))
        self._routes_endpoint_works = True
        return routes

    async def _check_routes_endpoint(self) -> None:
        """Raise if the route list is gone. At most one extra request per provider."""
        async with self._routes_check:
            if self._routes_endpoint_works:
                return
            url = ROUTES_URL.format(origin=HOME_AIRPORT)
            response = await self._http.send("GET", url)
            if response.status_code == 404:
                raise ProviderResponseError(
                    self.provider,
                    f"{url} returned HTTP 404: the route list has probably moved",
                )
            self._http.decode_json(response, url)
            self._routes_endpoint_works = True

    async def get_route_network(self) -> dict[str, list[str]] | None:
        """None: Ryanair's route list comes one origin at a time."""
        return None

    # --- Fetch units for the cache -----------------------------------------------------

    def fetch_range(self, kind: LookupKind, date_from: date, date_to: date) -> tuple[date, date]:
        """Whole months: one request returns a month of fares or of timetable."""
        return month_bounds(date_from, date_to)

    async def fetch(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        start: date,
        end: date,
        currency: str = BASE_CURRENCY,
    ) -> Fetched:
        """Fares or timetable for every month from `start` to `end`."""
        if kind is LookupKind.FARES:
            fares = await self.get_daily_fares(origin, destination, start, end, currency)
            return Fetched(start, end, fares=fares)
        return Fetched(start, end, flights=await self._schedule(origin, destination, start, end))

    async def _schedule(
        self, origin: Airport, destination: Airport, date_from: date, date_to: date
    ) -> list[Leg]:
        """The timetable for every month the range touches, unfiltered within months."""
        legs: list[Leg] = []
        for month in month_starts(date_from, date_to):
            url = SCHEDULE_URL.format(
                origin=origin.iata, destination=destination.iata, year=month.year, month=month.month
            )
            payload = await self._http.get_json(url)
            legs.extend(
                parse_schedule(
                    payload,
                    origin=origin,
                    destination=destination,
                    year=month.year,
                    month=month.month,
                    fetched_at=self._clock(),
                )
            )
        return legs
