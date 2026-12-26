"""Stage 1 of the itinerary builder: one direction's legs into candidate journeys."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import timedelta

from flightsearch.domain import Airport, Journey, Leg


def build_journeys(
    legs: Iterable[Leg],
    departure_airports: frozenset[Airport],
    arrival_airports: frozenset[Airport],
    *,
    max_stops: int,
    min_connection: timedelta,
    max_layover: timedelta,
    allow_overnight: bool = True,
) -> list[Journey]:
    """Every journey from one airport set to the other, with up to `max_stops` stops.

    Legs between other airports are ignored, so the caller can pass every leg it has.
    A 1-stop journey joins A->H and H->B legs when the layover at H is between
    `min_connection` and `max_layover`, and not overnight unless `allow_overnight`. H must
    be outside both sets: a stop at another departure airport or a destination airport
    isn't a connection the user asked for.
    Connections can't change airport (BGY -> MXP) because `Journey` requires legs to meet.
    """
    legs = list(legs)
    journeys = [
        Journey.of(leg)
        for leg in legs
        if leg.origin in departure_airports and leg.destination in arrival_airports
    ]
    if max_stops >= 1:
        journeys.extend(
            journey
            for journey in _one_stop(
                legs, departure_airports, arrival_airports, min_connection, max_layover
            )
            if allow_overnight or not journey.connections[0].is_overnight
        )
    return journeys


def _one_stop(
    legs: list[Leg],
    departure_airports: frozenset[Airport],
    arrival_airports: frozenset[Airport],
    min_connection: timedelta,
    max_layover: timedelta,
) -> list[Journey]:
    endpoints = departure_airports | arrival_airports
    onward_from: defaultdict[Airport, list[Leg]] = defaultdict(list)
    for leg in legs:
        if leg.destination in arrival_airports and leg.origin not in endpoints:
            onward_from[leg.origin].append(leg)

    journeys: list[Journey] = []
    for first in legs:
        if first.origin not in departure_airports or first.destination in endpoints:
            continue
        for second in onward_from.get(first.destination, ()):
            layover = second.departure - first.arrival
            if min_connection <= layover <= max_layover:
                journeys.append(Journey.of(first, second))
    return journeys
