"""WizzAirProvider: Wizz Air's unofficial website API behind `FlightPriceProvider`.

- `get_daily_fares`: the calendar (`search/timetableV2`), the cheapest flight of each
  day with its price, at most 42 days per request.
- `get_flights_for_day`: the same endpoint for one day, with every departure. Only
  the cheapest has a price; the rest are CHECK legs.
- `get_routes`: the route map (`asset/map`), fetched once and kept.

For the cache, the fetch unit is the requested range rounded up to whole 42-day
windows, and one fetch fills both lookups: the timetable has the cheapest flight's
price and every departure of each day.

The calendar has no arrival times. They come from the smart search
(`search/SmartSearchCheapFlightsV2`), which gives each route's flight duration: one
request per origin, kept for the provider's lifetime. A route missing from it gets
one refetch; if it's still missing, its days are skipped with a warning. Arrival
times are never estimated (owner, 2026-12-07).

Prices are in the currency Wizz Air quotes, which is the departure airport's (GBP
from London Luton, HUF from Budapest), and can't be overridden. The provider doesn't
convert them: ranking uses `ExchangeRates`. To keep that currency per route, every
request carries exactly one route, because Wizz Air prices a whole request in the
first route's currency.

The API version in the URL changes often. `version.py` finds the new one when the old
one stops working, starting from a setting (`WIZZAIR_API_VERSION`, passed in as
`api_version`).

Each endpoint has a saved real response in `tests/fixtures/wizzair/`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from types import TracebackType
from typing import Self
from zoneinfo import ZoneInfo

import httpx

from flightsearch.domain import BASE_CURRENCY, Airport, Leg, Provider
from flightsearch.providers.base import (
    Fetched,
    LookupKind,
    ProviderRequestError,
    ProviderResponseError,
)
from flightsearch.providers.http import MAX_RETRY_AFTER_WAIT, ProviderHttpClient, utc_now
from flightsearch.providers.rate_limit import RateLimiter
from flightsearch.providers.wizzair.parsing import (
    parse_flight_durations,
    parse_route_network,
    parse_routes,
    parse_timetable,
    timetable_has_flights,
    validation_codes,
)
from flightsearch.providers.wizzair.version import GUESS_INTERVAL, ApiVersion, VersionStore

# The fallback when WIZZAIR_API_VERSION isn't set (see `flightsearch.settings`). Read from the
# homepage's `window.__NUXT__.config.apiUrl` on 2026-12-25; it changes every few days.
DEFAULT_API_VERSION = "29.33.0"
API_URL = "https://be.wizzair.com/{version}/Api/{path}"
TIMETABLE_PATH = "search/timetableV2"
SMART_SEARCH_PATH = "search/SmartSearchCheapFlightsV2"
MAP_PATH = "asset/map"

MAX_DAYS_PER_REQUEST = 42  # a longer range gets HTTP 400 InvalidTimeDateRange
NO_ROUTE = "InvalidMarket"  # the validation code for a route Wizz Air doesn't fly

# At most one request every 0.15 s: the owner's choice for personal use (2026-12-07),
# after two bursts of 10 requests, the second started 0.15 s apart, all got HTTP 200.
# Revisit before any public deployment.
DEFAULT_REQUEST_INTERVAL = 0.15

# A route flown all year, for checking whether an API version works.
CHECK_ORIGIN = Airport("SOF", "Sofia", "Sofia", "BG", 42.70, 23.41, ZoneInfo("Europe/Sofia"))
CHECK_DESTINATION = Airport("LTN", "Luton", "London", "GB", 51.87, -0.37, ZoneInfo("Europe/London"))

logger = logging.getLogger(__name__)


def date_windows(date_from: date, date_to: date, max_days: int) -> list[tuple[date, date]]:
    """Split an inclusive date range into consecutive windows of at most `max_days`."""
    if date_to < date_from:
        raise ValueError(
            f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
        )
    if max_days < 1:
        raise ValueError(f"max_days must be at least 1, got {max_days}")
    windows: list[tuple[date, date]] = []
    start = date_from
    while start <= date_to:
        end = min(start + timedelta(days=max_days - 1), date_to)
        windows.append((start, end))
        start = end + timedelta(days=1)
    return windows


class WizzAirProvider:
    """Fetches Wizz Air's calendars, flight durations and route map.

    Pass in an `httpx.AsyncClient` to share connections (or to test with a mock);
    otherwise the provider creates its own and closes it in `aclose()`. It can also be
    used as an async context manager: `async with WizzAirProvider() as wizz: ...`.
    """

    provider = Provider.WIZZAIR
    lists_every_flight = True
    quotes_requested_currency = False  # always the departure airport's currency

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        rate_limiter: RateLimiter | None = None,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        max_retry_after_wait: float = MAX_RETRY_AFTER_WAIT,
        clock: Callable[[], datetime] = utc_now,
        api_version: str = DEFAULT_API_VERSION,
        version_store: VersionStore | None = None,
        guess_interval: float = GUESS_INTERVAL,
    ) -> None:
        self._http = ProviderHttpClient(
            self.provider,
            client,
            rate_limiter=rate_limiter or RateLimiter(DEFAULT_REQUEST_INTERVAL),
            max_attempts=max_attempts,
            backoff_seconds=backoff_seconds,
            max_retry_after_wait=max_retry_after_wait,
            clock=clock,
            blocked_hint="probably blocked by Wizz Air's bot protection",
        )
        self._client = self._http.client
        self._clock = clock
        self._version = ApiVersion(
            api_version,
            works=self._version_works,
            store=version_store,
            clock=clock,
            guess_interval=guess_interval,
        )
        self._route_map: object | None = None
        self._durations: dict[str, dict[str, timedelta]] = {}  # origin -> destination -> duration
        self._refetched_for: set[tuple[str, str]] = set()  # routes already given their refetch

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

        `currency` is ignored: Wizz Air always prices in the departure airport's
        currency, and the legs say which. A route Wizz Air doesn't fly returns an
        empty list.
        """
        fares, _ = await self._timetable(origin, destination, date_from, date_to)
        return fares

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        """Every departure on `day`. The cheapest has its price; the others are CHECK legs."""
        _, flights = await self._timetable(origin, destination, day, day)
        return flights

    async def get_routes(self, origin: Airport) -> list[str]:
        """IATA codes of every airport Wizz Air flies to directly from `origin`, sorted.

        The route map covers the whole network, so it's fetched once and kept.
        """
        return parse_routes(await self._map(), origin=origin)

    async def get_route_network(self) -> dict[str, list[str]]:
        """Every airport's direct destinations: the route map covers the whole network."""
        return parse_route_network(await self._map())

    async def _map(self) -> object:
        if self._route_map is None:
            self._route_map = await self._api_json(
                "GET", MAP_PATH, params={"languageCode": "en-gb"}
            )
        return self._route_map

    # --- Fetch units for the cache -----------------------------------------------------

    def fetch_range(self, kind: LookupKind, date_from: date, date_to: date) -> tuple[date, date]:
        """Whole 42-day windows from `date_from`: a shorter request costs the same."""
        windows = date_windows(date_from, date_to, MAX_DAYS_PER_REQUEST)
        return date_from, date_from + timedelta(days=len(windows) * MAX_DAYS_PER_REQUEST - 1)

    async def fetch(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        start: date,
        end: date,
        currency: str = BASE_CURRENCY,
    ) -> Fetched:
        """Both lookups from the same timetable requests, whichever kind was asked for."""
        fares, flights = await self._timetable(origin, destination, start, end)
        return Fetched(start, end, fares=fares, flights=flights)

    # --- Calendar ----------------------------------------------------------------------

    async def _timetable(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
    ) -> tuple[list[Leg], list[Leg]]:
        """(cheapest flight of each day, every flight of each day) in the range."""
        payloads: list[object] = []
        for start, end in date_windows(date_from, date_to, MAX_DAYS_PER_REQUEST):
            payload = await self._fetch_timetable(origin, destination, start, end)
            if payload is None:
                return [], []  # Wizz Air doesn't fly this route at all
            payloads.append(payload)

        if not any(
            timetable_has_flights(p, origin=origin, destination=destination) for p in payloads
        ):
            return [], []  # nothing to time, so no need to look up the duration
        duration = await self._duration(origin, destination)
        if duration is None:
            return [], []

        fetched_at = self._clock()
        both: tuple[list[Leg], list[Leg]] = ([], [])
        for payload in payloads:
            for legs, every_flight in zip(both, (False, True), strict=True):
                parsed = parse_timetable(
                    payload,
                    origin=origin,
                    destination=destination,
                    duration=duration,
                    fetched_at=fetched_at,
                    every_flight=every_flight,
                )
                legs.extend(leg for leg in parsed if date_from <= leg.departure.date() <= date_to)
        return both

    async def _fetch_timetable(
        self, origin: Airport, destination: Airport, start: date, end: date
    ) -> object | None:
        """One window of one route. None if Wizz Air says the route doesn't exist."""
        body = _timetable_body(origin, destination, start, end)
        response = await self._api("POST", TIMETABLE_PATH, json=body)
        if response.status_code == 400:
            codes = validation_codes(_json_or_none(response))
            if NO_ROUTE in codes:
                return None
            raise ProviderRequestError(
                self.provider,
                f"{TIMETABLE_PATH} rejected {origin.iata}-{destination.iata} "
                f"{start}..{end}: HTTP 400 {codes or response.text[:200]}",
            )
        return self._http.decode_json(response, TIMETABLE_PATH)

    # --- Flight durations --------------------------------------------------------------

    async def _duration(self, origin: Airport, destination: Airport) -> timedelta | None:
        """The route's flight duration, refetching the origin's smart search once if needed."""
        if origin.iata not in self._durations:
            await self._fetch_durations(origin)
        duration = self._durations[origin.iata].get(destination.iata)
        route = (origin.iata, destination.iata)
        if duration is None and route not in self._refetched_for:
            self._refetched_for.add(route)
            await self._fetch_durations(origin)
            duration = self._durations[origin.iata].get(destination.iata)
        if duration is None:
            logger.warning(
                "Wizz Air has flights %s-%s but no flight duration for it; "
                "skipping the route rather than guessing arrival times",
                origin.iata,
                destination.iata,
            )
        return duration

    async def _fetch_durations(self, origin: Airport) -> None:
        body = {
            "departureStations": [origin.iata],
            "arrivalStations": None,
            "stdPlan": None,
            "isReturnFlight": False,
            "tripDuration": "anytime",
            "pax": 1,
            "dateFilterType": "Flexible",
            "departureDate": None,
            "returnDate": None,
        }
        payload = await self._api_json("POST", SMART_SEARCH_PATH, json=body)
        self._durations[origin.iata] = parse_flight_durations(payload, origin=origin)

    # --- API plumbing ------------------------------------------------------------------

    async def _api_json(
        self, method: str, path: str, *, params: dict[str, str] | None = None, json: object = None
    ) -> object:
        return self._http.decode_json(await self._api(method, path, params=params, json=json), path)

    async def _api(
        self, method: str, path: str, *, params: dict[str, str] | None = None, json: object = None
    ) -> httpx.Response:
        """A request to the versioned API, with whichever version works."""

        async def request(version: str) -> httpx.Response:
            url = API_URL.format(version=version, path=path)
            return await self._http.send(method, url, params=params, json=json)

        return await self._version.send(request)

    async def _version_works(self, version: str) -> bool:
        """Whether this version has flights we can read. A new version could change the
        format, and then it's no use to us."""
        today = self._clock().date()
        end = today + timedelta(days=MAX_DAYS_PER_REQUEST - 1)
        response = await self._http.send(
            "POST",
            API_URL.format(version=version, path=TIMETABLE_PATH),
            json=_timetable_body(CHECK_ORIGIN, CHECK_DESTINATION, today, end),
        )
        if response.status_code == 404:
            return False
        try:
            flights = parse_timetable(
                self._http.decode_json(response, TIMETABLE_PATH),
                origin=CHECK_ORIGIN,
                destination=CHECK_DESTINATION,
                duration=timedelta(hours=3),  # only the shape matters here
                fetched_at=self._clock(),
            )
        except (ProviderRequestError, ProviderResponseError) as exc:
            logger.warning("Wizz Air's API version %s exists but can't be read: %s", version, exc)
            return False
        if not flights:
            logger.warning("Wizz Air's API version %s exists but shows no flights", version)
        return bool(flights)


def _timetable_body(
    origin: Airport, destination: Airport, start: date, end: date
) -> dict[str, object]:
    return {
        # Exactly one route: Wizz Air prices a whole request in the first route's currency.
        "flightList": [
            {
                "departureStation": origin.iata,
                "arrivalStation": destination.iata,
                "from": start.isoformat(),
                "to": end.isoformat(),
            }
        ],
        "priceType": "regular",
        "adultCount": 1,
        "childCount": 0,
        "infantCount": 0,
    }


def _json_or_none(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None
