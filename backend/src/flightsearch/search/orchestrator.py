"""The orchestrator: runs a search from request to result (owner, 2026-12-25).

1. Resolve the locations to airports, and the dates to the days to fetch.
2. Ask each airline which routes it flies from both ends.
3. Fetch fares for the direct routes, every airline at once.
4. If the search allows a stop, choose where to connect and fetch those fares too; see
   `_fetch_connecting`.
5. Give the flights and exchange rates to the itinerary builder.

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
    PriceConfidence,
    Provider,
    SearchRequest,
    Trip,
)
from flightsearch.logs import count_saved_lookups, fields
from flightsearch.providers.base import ProviderError, RefreshableProvider
from flightsearch.providers.http import utc_now
from flightsearch.reference import ExchangeRateError, LocationResolver
from flightsearch.search.builder import CalendarCell, build_trips_and_calendar
from flightsearch.search.constraints import (
    FetchWindows,
    arrival_day_offset,
    fetch_windows,
    onward_window,
)
from flightsearch.search.describe import describe_places, describe_request, why_no_trips
from flightsearch.search.hubs import Link, choose_hubs
from flightsearch.search.refresh import FlightRef, RefreshedTrip, refresh_flight
from flightsearch.search.totals import trip_total

logger = logging.getLogger(__name__)

# A search with stops makes hundreds of lookups, so they run one at a time (owner,
# 2026-12-27). At most this many run or wait: a longer queue would outlast the web page's
# 5-minute limit, and its searches would still run with nobody waiting for them.
MAX_SEARCHES_WITH_STOPS = 5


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
    routes: tuple[Route, ...]  # its direct routes between the two ends
    lookups: int
    failed_lookups: int
    failed: bool  # nothing useful came back: no route list, or no fares for any route
    seconds: float
    connecting_routes: tuple[Route, ...] = ()  # its routes to and from the hubs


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
    hubs: tuple[Airport, ...] = ()  # where connections were tried, best connected first
    calendar: tuple[CalendarCell, ...] = ()  # by day, then nights; only for flexible dates

    @property
    def routes(self) -> frozenset[Route]:
        """Every direct route checked. Empty when no airline flies direct."""
        return frozenset(route for report in self.airlines for route in report.routes)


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
    max_stops: int
    max_layover: timedelta


@dataclass(slots=True)
class _AirlineRun:
    """One airline's progress through a search."""

    provider: RefreshableProvider
    served: dict[Airport, list[Airport]] = field(default_factory=dict)  # from each end
    routes: list[Route] = field(default_factory=list)
    connecting: list[Route] = field(default_factory=list)
    legs: list[Leg] = field(default_factory=list)
    lookups: int = 0
    routes_with_fares: int = 0  # fare lookups that worked, even if they found no flights
    errors: list[ProviderError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    seconds: float = 0.0  # time with lookups running, not counting waits for other airlines
    _running: int = 0
    _running_since: float = 0.0

    @property
    def name(self) -> str:
        return AIRLINE_NAMES[self.provider.provider]

    @property
    def failed(self) -> bool:
        if not self.errors:
            return False
        if self.routes or self.connecting:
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

    async def timed(self, work: Awaitable[None]) -> None:
        """Do some of this airline's work, adding its time. Overlapping work counts once."""
        if self._running == 0:
            self._running_since = time.perf_counter()
        self._running += 1
        try:
            await work
        finally:
            self._running -= 1
            if self._running == 0:
                self.seconds += time.perf_counter() - self._running_since

    def log(self, saved: int) -> None:
        logger.info(
            "%s: %d direct and %d connecting routes, %d lookups (%d saved, %d failed), "
            "%d flights in %.2f s",
            self.name,
            len(self.routes),
            len(self.connecting),
            self.lookups,
            saved,
            len(self.errors),
            len(self.legs),
            self.seconds,
            extra=fields(
                event="airline",
                airline=self.provider.provider,
                lookups=self.lookups,
                saved_lookups=saved,
                failed_lookups=len(self.errors),
                flights=len(self.legs),
                seconds=round(self.seconds, 2),
            ),
        )

    def report(self) -> AirlineReport:
        return AirlineReport(
            provider=self.provider.provider,
            routes=tuple(sorted(self.routes, key=str)),
            connecting_routes=tuple(sorted(self.connecting, key=str)),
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


class TooManySearchesError(Exception):
    """Too many searches with stops are already waiting their turn."""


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
        self._stops_turn = asyncio.Lock()
        self._searches_with_stops = 0  # running and waiting

    async def search(self, request: SearchRequest) -> SearchResult:
        """The cheapest trips for a request.

        Raises a ValueError for a request that can't be searched: past dates
        (PastDatesError), dates that rule each other out (NoPossibleDatesError) or
        overlapping locations (LocationOverlapError).
        Unknown places raise UnknownAirportError or UnknownGroupError. If no airline
        could be checked, it raises AllAirlinesFailedError.

        Searches with stops take turns; TooManySearchesError means the queue is full.
        """
        plan = self._plan(request)
        if plan.max_stops == 0:
            return await self._run(request, plan)
        if self._searches_with_stops >= MAX_SEARCHES_WITH_STOPS:
            raise TooManySearchesError(
                "Too many searches with stops are running. Try again in a minute, "
                "or search direct flights only."
            )
        self._searches_with_stops += 1
        queued = time.perf_counter()
        try:
            async with self._stops_turn:
                return await self._run(request, plan, waited=time.perf_counter() - queued)
        finally:
            self._searches_with_stops -= 1

    async def _run(
        self, request: SearchRequest, plan: _Plan, *, waited: float = 0.0
    ) -> SearchResult:
        started = time.perf_counter()
        saved = count_saved_lookups()
        runs = [_AirlineRun(provider) for provider in self._providers]
        async with asyncio.TaskGroup() as tasks:
            rates_task = tasks.create_task(self._rates())
            await asyncio.gather(*(run.timed(self._find_routes(run, plan)) for run in runs))
            for run in runs:
                tasks.create_task(run.timed(_fetch_direct(run, plan)))
            hubs = await _fetch_connecting(runs, plan) if plan.max_stops > 0 else []
        for run in runs:
            run.log(saved[run.provider.provider])
        rates = rates_task.result()

        reports = tuple(run.report() for run in runs)
        warnings = [warning for run in runs for warning in run.all_warnings()]
        if all(report.failed for report in reports):
            raise AllAirlinesFailedError(warnings)

        now = self._clock()
        legs = [leg for run in runs for leg in run.legs if leg.departure > now]
        warnings += _currency_warnings(legs, rates)
        trips, calendar = build_trips_and_calendar(
            legs,
            origins=plan.origins,
            destinations=plan.destinations,
            request=request,
            rates=rates,
        )
        seconds = time.perf_counter() - started
        result = SearchResult(
            trips=tuple(trips),
            warnings=tuple(warnings),
            airlines=reports,
            rates=rates,
            seconds=seconds,
            hubs=tuple(hubs),
            calendar=tuple(calendar),
        )
        _log_search(request, plan, result, legs, saved=saved.total(), waited=waited)
        return result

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
        now, started = self._clock(), time.perf_counter()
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
        result = RefreshedTrip(
            trip=Trip(
                Journey(tuple(legs[:split])), Journey(tuple(legs[split:])) if inbound else None
            ),
            warnings=tuple(warning for _, warning in refreshed if warning is not None),
            rates=await self._rates(),
        )
        seconds = time.perf_counter() - started
        logger.info(
            "Price refreshed: %s, now %s, in %.2f s",
            ", ".join(_flight(flight) for flight in flights),
            _price(result.trip, result.rates),
            seconds,
            extra=fields(event="refresh", seconds=round(seconds, 2)),
        )
        return result

    def _provider_for(self, flight: FlightRef) -> RefreshableProvider:
        for provider in self._providers:
            if provider.provider is flight.provider:
                return provider
        raise ValueError(f"{AIRLINE_NAMES[flight.provider]} isn't one of the airlines in use")

    def _plan(self, request: SearchRequest) -> _Plan:
        places = self._resolver.resolve_request(request)
        windows = fetch_windows(request.dates, arrival_day_offset(request))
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
            max_stops=request.max_stops,
            max_layover=request.max_layover,
        )

    async def _find_routes(self, run: _AirlineRun, plan: _Plan) -> None:
        """Where the airline flies from each end, leaving out airports we don't know."""
        ends = set(plan.origins)
        if plan.windows.inbound is not None or plan.max_stops > 0:
            ends |= plan.destinations
        ordered = sorted(ends, key=lambda airport: airport.iata)
        lists = await asyncio.gather(
            *(run.attempt(run.provider.get_routes(airport)) for airport in ordered)
        )
        for airport, codes in zip(ordered, lists, strict=True):
            found = (self._resolver.find_airport(code) for code in codes or ())
            run.served[airport] = [other for other in found if other is not None]

    async def _rates(self) -> ExchangeRates | None:
        try:
            return await self._load_rates()
        except ExchangeRateError as exc:
            logger.warning("Exchange rates unavailable: %s", exc)
            return None


def _log_search(
    request: SearchRequest,
    plan: _Plan,
    result: SearchResult,
    legs: Collection[Leg],
    *,
    saved: int,
    waited: float,
) -> None:
    """The one line that says what was asked and what came of it."""
    reason = None
    if result.trips:
        count = "1 trip" if len(result.trips) == 1 else f"{len(result.trips)} trips"
        found = f"{count} from {_price(result.trips[0], result.rates)}"
    else:
        reason = why_no_trips(
            legs,
            plan.origins,
            plan.destinations,
            any_routes=any(report.routes or report.connecting_routes for report in result.airlines),
            round_trip=request.is_round_trip,
        )
        found = f"no trips, {reason}"
    lookups = sum(report.lookups for report in result.airlines)
    failed = sum(report.failed_lookups for report in result.airlines)
    logger.info(
        "Search finished: %s. Result: %s. %d lookups (%d saved, %d failed) in %.2f s%s",
        describe_request(request),
        found,
        lookups,
        saved,
        failed,
        result.seconds,
        f" after waiting {waited:.2f} s" if waited >= 0.01 else "",
        extra=fields(
            event="search",
            origin=describe_places(request.origin),
            destination=describe_places(request.destination),
            max_stops=request.max_stops,
            trips=len(result.trips),
            no_trips_reason=reason,
            lookups=lookups,
            saved_lookups=saved,
            failed_lookups=failed,
            seconds=round(result.seconds, 2),
            waited_seconds=round(waited, 2),
        ),
    )


def _price(trip: Trip, rates: ExchangeRates | None) -> str:
    total = trip_total(trip, rates)
    parts = [
        f"{money.amount:.2f} {money.currency}"
        for money in (total.euros, *total.unconverted)
        if money is not None
    ]
    if total.check_price:
        parts.append("a price to check")
    return " + ".join(parts)


def _flight(flight: FlightRef) -> str:
    return (
        f"{AIRLINE_NAMES[flight.provider]} {flight.origin.iata}-{flight.destination.iata} "
        f"{flight.departure:%Y-%m-%d %H:%M}"
    )


def _from_today(window: DateWindow, departures: Iterable[Airport], now: datetime) -> DateWindow:
    """The window without days already over at every departure airport."""
    today = min(now.astimezone(airport.timezone).date() for airport in departures)
    if window.end < today:
        raise PastDatesError(
            f"The last possible departure, {window.end.isoformat()}, is in the past"
        )
    return DateWindow(max(window.start, today), window.end)


# --- One airline -----------------------------------------------------------------------


async def _fetch_direct(run: _AirlineRun, plan: _Plan) -> None:
    outbound = _direct_routes(run, plan.origins, plan.destinations)
    inbound: list[Route] = []
    if plan.windows.inbound is not None:
        inbound = _direct_routes(run, plan.destinations, plan.origins)
    run.routes = [*outbound, *inbound]

    async with asyncio.TaskGroup() as tasks:
        for route in outbound:
            tasks.create_task(_outbound_fares(run, route, plan))
        if plan.windows.inbound is not None:
            for route in inbound:
                tasks.create_task(_direct_fares(run, route, plan.windows.inbound, plan.currency))


def _direct_routes(
    run: _AirlineRun, origins: Collection[Airport], destinations: Collection[Airport]
) -> list[Route]:
    return [
        Route(origin, destination)
        for origin in origins
        for destination in run.served[origin]
        if destination in destinations
    ]


async def _fetch_connecting(runs: Sequence[_AirlineRun], plan: _Plan) -> list[Airport]:
    """Fetch fares by way of every suitable airport, and return those airports.

    There's no limit on how many: one of 20 hid cheaper trips (owner, 2026-12-31).
    Route lists include seasonal routes, so to save lookups, one leg of the way out is
    fetched first for every possible hub, and only hubs with flights on these dates get
    the rest. It's the leg at the end of the trip with fewer routes.
    """
    from_origins = _links(runs, plan.origins)
    from_destinations = _links(runs, plan.destinations)
    possible = set(choose_hubs(from_origins, from_destinations))

    def size(links: list[Link]) -> int:
        return sum(hub in possible for _, hub in links)

    origins_first = size(from_origins) <= size(from_destinations)

    def is_first(route: Route) -> bool:
        if origins_first:
            return route.origin in plan.origins
        return route.destination in plan.destinations

    await _fetch_hub_fares(runs, plan, possible, is_first)
    flown: list[Link] = []
    for run in runs:
        flights = {(leg.origin, leg.destination) for leg in run.legs}
        for route in run.connecting:
            if (route.origin, route.destination) in flights:
                ends = (route.origin, route.destination)
                flown.append(ends if origins_first else (ends[1], ends[0]))
    hubs = choose_hubs(
        flown if origins_first else from_origins,
        from_destinations if origins_first else flown,
    )
    unused = possible.difference(hubs)
    for run in runs:
        # In place, because direct fares may still be arriving in this list.
        run.legs[:] = [leg for leg in run.legs if unused.isdisjoint((leg.origin, leg.destination))]
    await _fetch_hub_fares(runs, plan, hubs, lambda route: not is_first(route))
    return hubs


def _links(runs: Iterable[_AirlineRun], ends: Collection[Airport]) -> list[Link]:
    """Every airline's routes together, since a journey can change airline at the stop."""
    return [
        (end, other)
        for run in runs
        for end, served in run.served.items()
        if end in ends
        for other in served
    ]


async def _fetch_hub_fares(
    runs: Iterable[_AirlineRun],
    plan: _Plan,
    hubs: Collection[Airport],
    wanted: Callable[[Route], bool],
) -> None:
    async def fetch(run: _AirlineRun) -> None:
        routes = [entry for entry in _connecting_routes(run, plan, hubs) if wanted(entry[0])]
        run.connecting += [route for route, _ in routes]
        await asyncio.gather(
            *(_connecting_fares(run, route, window, plan.currency) for route, window in routes)
        )

    await asyncio.gather(*(run.timed(fetch(run)) for run in runs))


def _connecting_routes(
    run: _AirlineRun, plan: _Plan, hubs: Collection[Airport]
) -> list[tuple[Route, DateWindow]]:
    """The airline's routes to and from the hubs, with the days to fetch for each.

    Every route is taken to run both ways, so the hubs' own route lists, one more request
    each, aren't needed. If one doesn't, its fares come back empty.
    """
    links = [link for link in _links([run], plan.origins | plan.destinations) if link[1] in hubs]
    directions = [(plan.origins, plan.windows.outbound, plan.be_there_on)]
    if plan.windows.inbound is not None:
        directions.append((plan.destinations, plan.windows.inbound, None))

    routes: list[tuple[Route, DateWindow]] = []
    for departures, window, arrive_before in directions:
        onward = onward_window(window, plan.max_layover, arrive_before=arrive_before)
        if onward is None:
            continue
        for end, hub in links:
            if end in departures:
                routes.append((Route(end, hub), window))
            else:
                routes.append((Route(hub, end), onward))
    return routes


async def _connecting_fares(
    run: _AirlineRun, route: Route, window: DateWindow, currency: str
) -> None:
    """Only flights with a known price are connected, so every total is a real one."""
    legs = await _fares(run, route, window, currency)
    run.legs += [leg for leg in legs if leg.price_confidence is PriceConfidence.EXACT]


async def _direct_fares(run: _AirlineRun, route: Route, window: DateWindow, currency: str) -> None:
    run.legs += await _fares(run, route, window, currency)


async def _fares(run: _AirlineRun, route: Route, window: DateWindow, currency: str) -> list[Leg]:
    legs = await run.attempt(
        run.provider.get_daily_fares(
            route.origin, route.destination, window.start, window.end, currency
        )
    )
    if legs is None:
        return []
    run.routes_with_fares += 1
    return legs


async def _outbound_fares(run: _AirlineRun, route: Route, plan: _Plan) -> None:
    """Outbound fares and, for "be there on", flights that land in time the day before.

    The fares only show each day's cheapest flight. If that one lands on the target date,
    the day's other flights may still work, but their prices are usually unknown.
    """
    fares = await _fares(run, route, plan.windows.outbound, plan.currency)
    run.legs += fares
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
