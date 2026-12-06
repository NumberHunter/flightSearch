"""The itinerary builder: legs in, the cheapest matching trips out.

Pure and synchronous: no I/O, no clock. The orchestrator fetches legs and calls
`build_trips` again whenever more arrive, so results can improve as lookups finish.

Stages:
1. Journeys: each direction's legs become candidate journeys (`journeys.py`).
2. Constraints: the date mode becomes checks on journeys and pairs (`constraints.py`).
3. Pairing and ranking: outbound x return journeys that pass every check, ranked.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Iterator
from datetime import datetime
from decimal import Decimal

from flightsearch.domain import (
    BASE_CURRENCY,
    Airport,
    CurrencyMismatchError,
    ExchangeRates,
    Journey,
    Leg,
    Money,
    PriceConfidence,
    SearchRequest,
    Trip,
)
from flightsearch.search.constraints import Constraints, compile_constraints
from flightsearch.search.journeys import build_journeys

# Fully priced trips rank before "check price" trips, whatever their prices.
_PRICED, _CHECK = 0, 1

RankKey = tuple[int, Decimal, datetime, datetime]


def build_trips(
    legs: Iterable[Leg],
    *,
    origins: frozenset[Airport],
    destinations: frozenset[Airport],
    request: SearchRequest,
    rates: ExchangeRates | None = None,
) -> list[Trip]:
    """The best `request.max_results` trips that can be made from `legs`.

    `origins` and `destinations` are the request's resolved location sets; they must
    not overlap, since each leg's direction is decided by which set it starts in.
    `rates` are only needed when prices are in more than one currency.

    Ranking: every fully priced trip first, cheapest first; then the "check price"
    trips, by the sum of the prices that are known. Ties go to the earlier departure.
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
        )

    outbound = [j for j in journeys(origins, destinations) if constraints.accepts_outbound(j)]
    inbound: list[Journey] = []
    if constraints.round_trip:
        inbound = [j for j in journeys(destinations, origins) if constraints.accepts_inbound(j)]

    candidates = _pair(outbound, inbound, constraints)
    return heapq.nsmallest(request.max_results, candidates, key=lambda trip: rank_key(trip, rates))


def _pair(
    outbound: list[Journey], inbound: list[Journey], constraints: Constraints
) -> Iterator[Trip]:
    """Every trip passing the constraints. A generator, so only the best are kept."""
    if not constraints.round_trip:
        yield from (Trip(journey) for journey in outbound)
        return
    for out in outbound:
        for back in inbound:
            if constraints.accepts_pair(out, back):
                yield Trip(out, back)


def rank_key(trip: Trip, rates: ExchangeRates | None = None) -> RankKey:
    """Sort key: priced before check-price, then price in euros, then departure times."""
    if trip.price_confidence is PriceConfidence.EXACT:
        group = _PRICED
        total = trip.total_price(rates)
        amount = Decimal(0) if total is None else _in_euros(total, rates)
    else:
        group = _CHECK
        amount = sum(
            (_in_euros(leg.price, rates) for leg in trip.legs if leg.price is not None),
            Decimal(0),
        )
    returning = trip.inbound.departure if trip.inbound is not None else trip.outbound.departure
    return group, amount, trip.outbound.departure, returning


def _in_euros(price: Money, rates: ExchangeRates | None) -> Decimal:
    """Trips are compared in one currency, even when each is priced in another."""
    if price.currency == BASE_CURRENCY:
        return price.amount
    if rates is None:
        raise CurrencyMismatchError(
            f"Ranking a {price.currency} price needs exchange rates to {BASE_CURRENCY}"
        )
    return rates.convert(price, BASE_CURRENCY).amount
