"""EasyJetProvider: easyJet's unofficial website endpoints behind `FlightPriceProvider`.

- `get_daily_fares`: the fare calendar (`GetLowestDailyFares`). One request returns
  the route's whole published schedule (about 4 to 5 months), and the provider keeps
  only the requested dates. Nothing is kept between calls (owner, 2026-12-10): the
  cache layer will deal with the whole-schedule response.
- `get_flights_for_day`: the calendar's flight for that day. easyJet's full search,
  which lists every flight, is behind Akamai's bot protection, so the cheapest flight
  is the only one we can see. `lists_every_flight` is False to say so.
- `get_routes`: the route list embedded in the homepage, fetched once and kept.

For the cache, the fetch unit is today to the end of the published schedule, and one
fetch fills both lookups, since the calendar's flight is the only one we see.

Prices come in the requested currency (easyJet honours it). They're cached by
easyJet and can be a few euros off the live price.

Each endpoint has a saved real response in `tests/fixtures/easyjet/`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from types import TracebackType
from typing import Self

import httpx

from flightsearch.domain import BASE_CURRENCY, Airport, Leg, Provider
from flightsearch.providers.base import Fetched, LookupKind, ProviderRequestError
from flightsearch.providers.easyjet.parsing import (
    extract_valid_routes,
    parse_lowest_daily_fares,
    parse_route_network,
    parse_routes,
)
from flightsearch.providers.http import MAX_RETRY_AFTER_WAIT, ProviderHttpClient, utc_now
from flightsearch.providers.rate_limit import RateLimiter

BASE_URL = "https://www.easyjet.com"
LOWEST_DAILY_FARES_URL = BASE_URL + "/api/routepricing/v3/searchfares/GetLowestDailyFares"
HOMEPAGE_URL = BASE_URL + "/en/"

# At most one request every 0.15 s: the owner's choice for personal use (2026-12-10),
# after two bursts of 10 requests, the second started 0.15 s apart, all got HTTP 200.
# Revisit before any public deployment.
DEFAULT_REQUEST_INTERVAL = 0.15


class EasyJetProvider:
    """Fetches easyJet's fare calendars and route list.

    Pass in an `httpx.AsyncClient` to share connections (or to test with a mock);
    otherwise the provider creates its own and closes it in `aclose()`. It can also be
    used as an async context manager: `async with EasyJetProvider() as easyjet: ...`.
    """

    provider = Provider.EASYJET
    lists_every_flight = False  # only the cheapest flight of each day is visible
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
            blocked_hint="probably blocked by easyJet's bot protection (Akamai)",
        )
        self._client = self._http.client
        self._clock = clock
        self._valid_routes: object | None = None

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

        A route easyJet doesn't fly returns an empty list: the endpoint answers it
        with `[]`, the same as a route with no flights scheduled.
        """
        if date_to < date_from:
            raise ValueError(
                f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
            )
        legs = await self._calendar(origin, destination, currency)
        return [leg for leg in legs if date_from <= leg.departure.date() <= date_to]

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        """The cheapest flight on `day`, priced: the only one easyJet lets us see.

        There may be other flights that day; `lists_every_flight` is False for this
        provider so callers don't read the result as complete.
        """
        return await self.get_daily_fares(origin, destination, day, day)

    async def get_routes(self, origin: Airport) -> list[str]:
        """IATA codes of every airport easyJet flies to directly from `origin`, sorted.

        Routes that have ended are left out; seasonal ones that haven't started yet are
        kept. The homepage covers the whole network, so it's fetched once and kept.
        """
        return parse_routes(await self._routes(), origin=origin, today=self._clock().date())

    async def get_route_network(self) -> dict[str, list[str]]:
        """Every airport's direct destinations: the homepage lists the whole network."""
        return parse_route_network(await self._routes(), today=self._clock().date())

    # --- Fetch units for the cache -----------------------------------------------------

    def fetch_range(self, kind: LookupKind, date_from: date, date_to: date) -> tuple[date, date]:
        """From today (or `date_from`, if earlier) on: one request returns the whole
        schedule. `fetch` extends the end to the schedule's last day."""
        if date_to < date_from:
            raise ValueError(
                f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
            )
        return min(date_from, self._clock().date()), date_to

    async def fetch(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        start: date,
        end: date,
        currency: str = BASE_CURRENCY,
    ) -> Fetched:
        """The whole schedule from `start`, as both fares and flights."""
        legs = [
            leg
            for leg in await self._calendar(origin, destination, currency)
            if leg.departure.date() >= start
        ]
        last = max((leg.departure.date() for leg in legs), default=end)
        return Fetched(start, max(end, last), fares=legs, flights=list(legs))

    async def _calendar(self, origin: Airport, destination: Airport, currency: str) -> list[Leg]:
        """The route's whole published schedule: the cheapest flight of each day."""
        payload = await self._http.get_json(
            LOWEST_DAILY_FARES_URL,
            {
                "departureAirport": origin.iata,
                "arrivalAirport": destination.iata,
                "currency": currency,
            },
        )
        return parse_lowest_daily_fares(
            payload,
            origin=origin,
            destination=destination,
            currency=currency,
            fetched_at=self._clock(),
        )

    async def _routes(self) -> object:
        if self._valid_routes is None:
            self._valid_routes = await self._fetch_valid_routes()
        return self._valid_routes

    async def _fetch_valid_routes(self) -> object:
        response = await self._http.send("GET", HOMEPAGE_URL, headers={"Accept": "text/html"})
        if response.is_error:
            raise ProviderRequestError(
                self.provider, f"{HOMEPAGE_URL} returned HTTP {response.status_code}"
            )
        return extract_valid_routes(response.text)
