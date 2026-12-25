"""The orchestrator: runs a search from request to result (owner, 2026-12-25).

1. Resolve the locations to airports, and the dates to the days to fetch.
2. Ask each airline which of the possible routes it flies.
3. Fetch fares for those routes, every airline at once.
4. Give the flights and exchange rates to the itinerary builder.

It only knows the `RefreshableProvider` interface, not whether or how prices are saved.
Everything runs in this process and the result comes back when every lookup has
finished. There is no overall time limit; each airline's time is logged and reported, to
show whether one is needed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from flightsearch.domain import (
    AIRLINE_NAMES,
    BASE_CURRENCY,
    Airport,
    BeThereOn,
    DateWindow,
    ExchangeRates,
    Journey,
    Leg,
    Provider,
    SearchRequest,
    Trip,
)
from flightsearch.providers.base import ProviderError, RefreshableProvider
from flightsearch.providers.http import utc_now
from flightsearch.reference import ExchangeRateError, LocationResolver
from flightsearch.search.builder import build_trips
from flightsearch.search.constraints import FetchWindows, fetch_windows
from flightsearch.search.refresh import FlightRef, RefreshedTrip, refresh_flight

logger = logging.getLogger(__name__)


# --- What a search returns -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Route:
    """One direct route in one direction."""

    origin: Airport
    destination: Airport

    def __str__(self) -> str:
        return f"{self.origin.iata}-{self.destination.iata}"


@dataclass(frozen=True, slots=True)
class AirlineReport:
    """What one airline was asked, and how it went."""

    provider: Provider
    routes: tuple[Route, ...]  # the routes it flies that this search could use
    lookups: int
    failed_lookups: int
    failed: bool  # nothing useful came back: no route list, or no fares for any route
    seconds: float


@dataclass(frozen=True, slots=True)
class SearchResult:
    """The best trips, and enough about the search to explain them, or their absence.

    `rates` are the ones the trips were ranked with, for showing totals. None if they
    couldn't be loaded. Warnings are sentences to show to the user.
    """

    trips: tuple[Trip, ...]
    warnings: tuple[str, ...]
    airlines: tuple[AirlineReport, ...]
    rates: ExchangeRates | None
    seconds: float

    @property
    def routes(self) -> frozenset[Route]:
        """Every route checked. Empty when no airline flies between these places."""
        return frozenset(route for report in self.airlines for route in report.routes)


class UnsupportedSearchError(ValueError):
    """A valid request for something that isn't built yet."""


class PastDatesError(ValueError):
    """Every date the search could use has passed."""


class AllAirlinesFailedError(Exception):
    """No airline could be checked, so an empty result would be misleading."""

    def __init__(self, warnings: Iterable[str]) -> None:
        self.warnings = tuple(warnings)
        super().__init__("No airline could be checked. " + " ".join(self.warnings))


class RefreshFailedError(Exception):
    """An airline couldn't be asked for its current price."""


# --- Running a search ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Plan:
    """One search, resolved to airports and dates."""

    origins: frozenset[Airport]
    destinations: frozenset[Airport]
    windows: FetchWindows
    be_there_on: date | None
    currency: str


@dataclass(slots=True)
class _AirlineRun:
    """One airline's progress through a search."""

    provider: RefreshableProvider
    routes: list[Route] = field(default_factory=list)
    legs: list[Leg] = field(default_factory=list)
    lookups: int = 0
    routes_with_fares: int = 0  # fare lookups that worked, even if they found no flights
    errors: list[ProviderError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def name(self) -> str:
        return AIRLINE_NAMES[self.provider.provider]

    @property
    def failed(self) -> bool:
        if not self.errors:
            return False
        if self.routes:
            return self.routes_with_fares == 0
        return len(self.errors) == self.lookups

    async def attempt[T](self, lookup: Awaitable[T]) -> T | None:
        """The lookup's result, or None if the airline failed. Other errors are bugs in
        our code, so they aren't caught."""
        self.lookups += 1
        try:
            return await lookup
        except ProviderError as exc:
            logger.warning("%s lookup failed: %s", self.name, exc)
            self.errors.append(exc)
            return None

    def report(self) -> AirlineReport:
        return AirlineReport(
            provider=self.provider.provider,
            routes=tuple(sorted(self.routes, key=str)),
            lookups=self.lookups,
            failed_lookups=len(self.errors),
            failed=self.failed,
            seconds=self.seconds,
        )

    def all_warnings(self) -> list[str]:
        if not self.errors:
            return self.warnings
        # One warning per airline: after a block, every remaining lookup fails too.
        if self.failed:
            problem = f"{self.name} couldn't be checked"
        else:
            problem = (
                f"{self.name}: {len(self.errors)} of {self.lookups} lookups failed, "
                "so some flights may be missing"
            )
        return [f"{problem} ({self.errors[0]}).", *self.warnings]


class Orchestrator:
    """Runs searches over the given airlines. It doesn't own them: close them yourself.

    `load_rates` returns the exchange rates, e.g. `cached_exchange_rates` bound to a cache.
    """

    def __init__(
        self,
        providers: Sequence[RefreshableProvider],
        resolver: LocationResolver,
        load_rates: Callable[[], Awaitable[ExchangeRates]],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if not providers:
            raise ValueError("A search needs at least one airline")
        self._providers = tuple(providers)
        self._resolver = resolver
        self._load_rates = load_rates
        self._clock = clock

    async def search(self, request: SearchRequest) -> SearchResult:
        """The cheapest trips for a request.

        Raises a ValueError for a request that can't be searched: 1-stop trips
        (UnsupportedSearchError), past dates (PastDatesError), dates that rule each other
        out (NoPossibleDatesError) or overlapping locations (LocationOverlapError).
        Unknown places raise UnknownAirportError or UnknownGroupError. If no airline
        could be checked, it raises AllAirlinesFailedError.
        """
        started = time.perf_counter()
        plan = self._plan(request)
        runs = [_AirlineRun(provider) for provider in self._providers]
        async with asyncio.TaskGroup() as tasks:
            rates_task = tasks.create_task(self._rates())
            for run in runs:
                tasks.create_task(_check_airline(run, plan))
        rates = rates_task.result()

        reports = tuple(run.report() for run in runs)
        warnings = [warning for run in runs for warning in run.all_warnings()]
        if all(report.failed for report in reports):
            raise AllAirlinesFailedError(warnings)

        now = self._clock()
        legs = [leg for run in runs for leg in run.legs if leg.departure > now]
        warnings += _currency_warnings(legs, rates)
        trips = build_trips(
            legs,
            origins=plan.origins,
            destinations=plan.destinations,
            request=request,
            rates=rates,
        )
        seconds = time.perf_counter() - started
        logger.info(
            "Search finished in %.2f s: %d lookups, %d flights, %d trips",
            seconds,
            sum(report.lookups for report in reports),
            len(legs),
            len(trips),
        )
        return SearchResult(tuple(trips), tuple(warnings), reports, rates, seconds)

    async def refresh(
        self,
        outbound: Sequence[FlightRef],
        inbound: Sequence[FlightRef] | None = None,
        *,
        currency: str = BASE_CURRENCY,
    ) -> RefreshedTrip:
        """One trip's current prices, asked from the airlines again.

        Raises PastDatesError if a flight has left, ValueError if the flights don't make
        a trip, and RefreshFailedError if an airline couldn't be asked.
        """
        now = self._clock()
        flights = [*outbound, *(inbound or ())]
        if any(flight.departure <= now for flight in flights):
            raise PastDatesError("This trip has a flight that has already left")
        try:
            refreshed = await asyncio.gather(
                *(
                    refresh_flight(self._provider_for(flight), flight, currency, now)
                    for flight in flights
                )
            )
        except ProviderError as exc:
            raise RefreshFailedError(
                f"{AIRLINE_NAMES[exc.provider]} couldn't be checked ({exc})."
            ) from exc
        legs = [leg for leg, _ in refreshed]
        split = len(outbound)
        return RefreshedTrip(
            trip=Trip(
                Journey(tuple(legs[:split])), Journey(tuple(legs[split:])) if inbound else None
            ),
            warnings=tuple(warning for _, warning in refreshed if warning is not None),
            rates=await self._rates(),
        )

    def _provider_for(self, flight: FlightRef) -> RefreshableProvider:
        for provider in self._providers:
            if provider.provider is flight.provider:
                return provider
        raise ValueError(f"{AIRLINE_NAMES[flight.provider]} isn't one of the airlines in use")

    def _plan(self, request: SearchRequest) -> _Plan:
        if request.max_stops > 0:
            raise UnsupportedSearchError(
                "Trips with stops aren't supported yet: only direct flights can be searched"
            )
        places = self._resolver.resolve_request(request)
        windows = fetch_windows(request.dates)
        now = self._clock()
        outbound = _from_today(windows.outbound, places.origins, now)
        inbound = None
        if windows.inbound is not None:
            inbound = _from_today(windows.inbound, places.destinations, now)
        return _Plan(
            origins=places.origins,
            destinations=places.destinations,
            windows=FetchWindows(outbound, inbound),
            be_there_on=request.dates.target if isinstance(request.dates, BeThereOn) else None,
            currency=request.currency,
        )

    async def _rates(self) -> ExchangeRates | None:
        try:
            return await self._load_rates()
        except ExchangeRateError as exc:
            logger.warning("Exchange rates unavailable: %s", exc)
            return None


def _from_today(window: DateWindow, departures: Iterable[Airport], now: datetime) -> DateWindow:
    """The window without days already over at every departure airport."""
    today = min(now.astimezone(airport.timezone).date() for airport in departures)
    if window.end < today:
        raise PastDatesError(
            f"The last possible departure, {window.end.isoformat()}, is in the past"
        )
    return DateWindow(max(window.start, today), window.end)


# --- One airline -----------------------------------------------------------------------


async def _check_airline(run: _AirlineRun, plan: _Plan) -> None:
    started = time.perf_counter()
    outbound, inbound = await asyncio.gather(
        _routes(run, plan.origins, plan.destinations),
        _routes(run, plan.destinations if plan.windows.inbound else (), plan.origins),
    )
    run.routes = [*outbound, *inbound]

    async with asyncio.TaskGroup() as tasks:
        for route in outbound:
            tasks.create_task(_outbound_fares(run, route, plan))
        if plan.windows.inbound is not None:
            for route in inbound:
                tasks.create_task(_fares(run, route, plan.windows.inbound, plan.currency))

    run.seconds = time.perf_counter() - started
    logger.info(
        "%s: %d routes, %d lookups (%d failed), %d flights in %.2f s",
        run.name,
        len(run.routes),
        run.lookups,
        len(run.errors),
        len(run.legs),
        run.seconds,
    )


async def _routes(
    run: _AirlineRun, origins: Collection[Airport], destinations: Collection[Airport]
) -> list[Route]:
    """The routes this airline flies from any of `origins` to any of `destinations`."""
    ordered = sorted(origins, key=lambda airport: airport.iata)
    served = await asyncio.gather(
        *(run.attempt(run.provider.get_routes(origin)) for origin in ordered)
    )
    return [
        Route(origin, destination)
        for origin, codes in zip(ordered, served, strict=True)
        for destination in destinations
        if codes is not None and destination.iata in codes
    ]


async def _fares(run: _AirlineRun, route: Route, window: DateWindow, currency: str) -> list[Leg]:
    legs = await run.attempt(
        run.provider.get_daily_fares(
            route.origin, route.destination, window.start, window.end, currency
        )
    )
    if legs is None:
        return []
    run.routes_with_fares += 1
    run.legs += legs
    return legs


async def _outbound_fares(run: _AirlineRun, route: Route, plan: _Plan) -> None:
    """Outbound fares and, for "be there on", flights that land in time the day before.

    The fares only show each day's cheapest flight. If that one lands on the target date,
    the day's other flights may still work, but their prices are usually unknown.
    """
    fares = await _fares(run, route, plan.windows.outbound, plan.currency)
    target = plan.be_there_on
    if target is None:
        return
    day_before = target - timedelta(days=1)
    if not any(
        leg.departure.date() == day_before and leg.arrival.date() >= target for leg in fares
    ):
        return
    if not run.provider.lists_every_flight:
        run.warnings.append(
            f"{run.name} {route} on {day_before.isoformat()}: the cheapest flight lands too "
            "late, and its other flights that day can't be checked."
        )
        return
    flights = await run.attempt(
        run.provider.get_flights_for_day(route.origin, route.destination, day_before)
    )
    run.legs += [leg for leg in flights or [] if leg.arrival.date() < target]


def _currency_warnings(legs: Iterable[Leg], rates: ExchangeRates | None) -> list[str]:
    """Say so when some fares can't be compared with the rest."""
    currencies = {leg.price.currency for leg in legs if leg.price is not None}
    if rates is None:
        if currencies <= {BASE_CURRENCY}:
            return []
        reason = "Exchange rates couldn't be loaded"
        missing = currencies - {BASE_CURRENCY}
    else:
        missing = {currency for currency in currencies if not rates.covers(currency)}
        if not missing:
            return []
        reason = "There's no exchange rate for some fares"
    codes = ", ".join(sorted(missing))
    return [f"{reason}, so trips priced in {codes} are listed after the others."]
