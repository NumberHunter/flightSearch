"""The itinerary builder: legs in, the cheapest matching trips out.

Pure and synchronous: no I/O, no clock. The orchestrator fetches legs and calls
`build_trips` again whenever more arrive, so results can improve as lookups finish.

Stages:
1. Journeys: each direction's legs become candidate journeys (`journeys.py`).
2. Constraints: the date mode becomes checks on journeys and pairs (`constraints.py`).
3. Pairing and ranking: outbound x return journeys that pass every check, ranked. The same
   pass fills the price calendar for flexible dates.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from flightsearch.domain import (
    Airport,
    ExchangeRates,
    FlexibleDates,
    Journey,
    Leg,
    SearchRequest,
    Trip,
)
from flightsearch.search.constraints import Constraints, compile_constraints
from flightsearch.search.journeys import build_journeys
from flightsearch.search.totals import trip_total

# Trips rank by group first, whatever their prices: fully priced, then fully priced but with
# a currency that can't be converted, then "check price".
_PRICED, _NOT_COMPARABLE, _CHECK = 0, 1, 2

RankKey = tuple[int, Decimal, tuple[tuple[str, Decimal], ...], datetime, datetime]

# How many trips the page can show for one departure day and length of stay.
TRIPS_PER_CELL = 5


@dataclass(frozen=True, slots=True)
class CalendarCell:
    """The cheapest trips leaving on `day` and staying `nights` (None if one-way)."""

    day: date
    nights: int | None
    trips: tuple[Trip, ...]  # cheapest first, never empty


def build_trips(
    legs: Iterable[Leg],
    *,
    origins: frozenset[Airport],
    destinations: frozenset[Airport],
    request: SearchRequest,
    rates: ExchangeRates | None = None,
) -> list[Trip]:
    """The trips from `build_trips_and_calendar`, without the calendar."""
    trips, _ = build_trips_and_calendar(
        legs, origins=origins, destinations=destinations, request=request, rates=rates
    )
    return trips


def build_trips_and_calendar(
    legs: Iterable[Leg],
    *,
    origins: frozenset[Airport],
    destinations: frozenset[Airport],
    request: SearchRequest,
    rates: ExchangeRates | None = None,
) -> tuple[list[Trip], list[CalendarCell]]:
    """The best `request.max_results` trips that can be made from `legs`, and the calendar.

    `origins` and `destinations` are the request's resolved location sets; they must
    not overlap, since each leg's direction is decided by which set it starts in.
    `rates` compare prices in different currencies.

    Ranking: every fully priced trip first, cheapest first; then trips priced in a
    currency `rates` can't convert (any but EUR if there are no rates); then the "check
    price" trips, by the sum of the prices that are known. Ties go to the earlier
    departure.

    The calendar covers every trip, not only the best, by day and nights. Only flexible
    dates have one. It leaves out trips whose whole price isn't known in euros.
    """
    if not origins or not destinations:
        raise ValueError("Origins and destinations must each have at least one airport")
    if overlap := origins & destinations:
        codes = ", ".join(sorted(airport.iata for airport in overlap))
        raise ValueError(f"Airports can't be both an origin and a destination: {codes}")

    legs = list(legs)
    constraints = compile_constraints(request)

    def journeys(departures: frozenset[Airport], arrivals: frozenset[Airport]) -> list[Journey]:
        return build_journeys(
            legs,
            departures,
            arrivals,
            max_stops=request.max_stops,
            min_connection=request.min_connection,
            max_layover=request.max_layover,
            allow_overnight=request.allow_overnight_connections,
        )

    outbound = [j for j in journeys(origins, destinations) if constraints.accepts_outbound(j)]
    inbound: list[Journey] = []
    if constraints.round_trip:
        inbound = [j for j in journeys(destinations, origins) if constraints.accepts_inbound(j)]

    best = _Cheapest(request.max_results)
    cells: dict[tuple[date, int], _Cheapest] = {}
    has_calendar = isinstance(request.dates, FlexibleDates)
    for trip in _pair(outbound, inbound, constraints):
        key = rank_key(trip, rates)
        best.add(key, trip)
        if has_calendar and key[0] == _PRICED:
            cell = (trip.outbound.departure.date(), -1 if trip.nights is None else trip.nights)
            if cell not in cells:
                cells[cell] = _Cheapest(TRIPS_PER_CELL)
            cells[cell].add(key, trip)
    calendar = [
        CalendarCell(day, None if nights < 0 else nights, tuple(cells[day, nights].trips()))
        for day, nights in sorted(cells)
    ]
    return best.trips(), calendar


class _Cheapest:
    """Keeps the `limit` best trips added. The first added wins a tie."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._kept: list[tuple[RankKey, Trip]] = []
        self._worst: RankKey | None = None  # once full, only better trips are kept

    def add(self, key: RankKey, trip: Trip) -> None:
        if self._worst is not None and key >= self._worst:
            return
        self._kept.append((key, trip))
        if len(self._kept) >= 4 * self._limit:
            self._trim()

    def trips(self) -> list[Trip]:
        self._trim()
        return [trip for _, trip in self._kept]

    def _trim(self) -> None:
        self._kept.sort(key=lambda item: item[0])
        del self._kept[self._limit :]
        if len(self._kept) == self._limit:
            self._worst = self._kept[-1][0]


def _pair(
    outbound: list[Journey], inbound: list[Journey], constraints: Constraints
) -> Iterator[Trip]:
    """Every trip passing the constraints. A generator, so they needn't all be kept."""
    if not constraints.round_trip:
        yield from (Trip(journey) for journey in outbound)
        return
    for out in outbound:
        for back in inbound:
            if constraints.accepts_pair(out, back):
                yield Trip(out, back)


def rank_key(trip: Trip, rates: ExchangeRates | None = None) -> RankKey:
    """Sort key: the trip's group (see `build_trips`), price in euros, departure times.

    A price that can't be converted to euros isn't counted in the euro amount. It comes
    next in the key, by currency, so two trips in the same currency still rank cheapest
    first.
    """
    total = trip_total(trip, rates)
    if total.check_price:
        group = _CHECK
    elif total.unconverted:
        group = _NOT_COMPARABLE
    else:
        group = _PRICED
    returning = trip.inbound.departure if trip.inbound is not None else trip.outbound.departure
    return (
        group,
        Decimal(0) if total.euros is None else total.euros.amount,
        tuple((price.currency, price.amount) for price in total.unconverted),
        trip.outbound.departure,
        returning,
    )
