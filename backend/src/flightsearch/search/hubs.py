"""Choosing where a 1-stop journey can connect (owner, 2026-12-26)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from flightsearch.domain import Airport

# The two flights can add at most 100% to the direct distance.
MAX_DETOUR = 2.0
# Every hub needs several fare lookups, so this limits a search's size.
MAX_HUBS = 20

# An airport at one end of the trip, and one it has a flight to.
Link = tuple[Airport, Airport]


def choose_hubs(
    origin_links: Iterable[Link],
    destination_links: Iterable[Link],
    *,
    max_detour: float = MAX_DETOUR,
    max_hubs: int | None = None,
) -> list[Airport]:
    """The airports to connect at, those with the most usable routes first.

    Give one link per airline that flies it, so a route two airlines fly counts twice.
    Ties go to the smaller detour. Airports at either end of the trip are never hubs.
    `max_hubs` keeps only the first ones.
    """
    origins, from_origin = _by_hub(origin_links)
    destinations, from_destination = _by_hub(destination_links)
    ranked: list[tuple[int, float, str, Airport]] = []
    for hub in from_origin.keys() & from_destination.keys() - origins - destinations:
        detour = min(
            (start.distance_km(hub) + hub.distance_km(end)) / start.distance_km(end)
            for start in from_origin[hub]
            for end in from_destination[hub]
        )
        if detour <= max_detour:
            routes = len(from_origin[hub]) + len(from_destination[hub])
            ranked.append((-routes, detour, hub.iata, hub))
    return [hub for *_, hub in sorted(ranked, key=lambda entry: entry[:3])[:max_hubs]]


def _by_hub(links: Iterable[Link]) -> tuple[set[Airport], dict[Airport, list[Airport]]]:
    """The airports at this end, and which of them each other airport is linked to."""
    ends: set[Airport] = set()
    by_hub: defaultdict[Airport, list[Airport]] = defaultdict(list)
    for end, hub in links:
        ends.add(end)
        by_hub[hub].append(end)
    return ends, by_hub
