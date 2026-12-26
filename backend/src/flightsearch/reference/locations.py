"""Turning a request's location specs into the airports to search.

`SearchRequest` stores what the user asked for ("any Milan airport", "within 150 km
of Varna"), so a saved search picks up changes to groups and airports. This resolver
looks the specs up in the reference data just before a search runs. It also reads the
short text form the command line and the search page use, e.g. "VAR,SOF" or "VAR+150km".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from flightsearch.domain import (
    Airport,
    AirportSpec,
    GroupSpec,
    LocationSpec,
    RadiusSpec,
    SearchRequest,
)
from flightsearch.reference.airports import AirportRepository
from flightsearch.reference.groups import AirportGroupRepository


class LocationOverlapError(ValueError):
    """The origin and destination sets share airports."""

    def __init__(self, shared: frozenset[Airport]) -> None:
        self.shared = shared
        codes = ", ".join(sorted(airport.iata for airport in shared))
        super().__init__(f"These airports are in both the origin and the destination: {codes}")


@dataclass(frozen=True, slots=True)
class ResolvedLocations:
    """A request's origin and destination airports. Never empty, never overlapping."""

    origins: frozenset[Airport]
    destinations: frozenset[Airport]


# An airport code and a distance: VAR+150km. The "km" is optional.
_RADIUS = re.compile(r"([A-Za-z]{3})\+(\d+(?:\.\d+)?)(?:km)?", re.IGNORECASE)


class LocationResolver:
    def __init__(self, airports: AirportRepository, groups: AirportGroupRepository) -> None:
        self._airports = airports
        self._groups = groups

    def find_airport(self, code: str) -> Airport | None:
        """The airport with this code, or None if we don't know it."""
        return self._airports.find(code)

    def resolve(self, specs: Iterable[LocationSpec]) -> frozenset[Airport]:
        """Every airport the specs cover, merged into one set.

        Raises UnknownAirportError or UnknownGroupError for codes not in the data.
        """
        found: set[Airport] = set()
        for spec in specs:
            match spec:
                case AirportSpec(code=code):
                    found.add(self._airports.get(code))
                case GroupSpec(group=code):
                    found.update(self._groups.get(code).airports)
                case RadiusSpec(code=code, km=km):
                    centre = self._airports.get(code)
                    # The centre is 0 km from itself, so it's always included.
                    found.update(
                        self._airports.within_radius(centre.latitude, centre.longitude, km)
                    )
        return frozenset(found)

    def parse(self, text: str) -> tuple[LocationSpec, ...]:
        """Specs from comma-separated places: airports, groups or `VAR+150km`.

        A code that is both a group and an airport (BER, OSL) means the group (owner,
        2026-12-06). Raises ValueError for text that isn't a place, and
        UnknownAirportError for a code that is neither.
        """
        return tuple(self._parse_place(place.strip()) for place in text.split(","))

    def _parse_place(self, place: str) -> LocationSpec:
        if radius := _RADIUS.fullmatch(place):
            return RadiusSpec(self._airports.get(radius[1]).iata, float(radius[2]))
        if self._groups.find(place) is not None:
            return GroupSpec(place)
        if not (len(place) == 3 and place.isascii() and place.isalpha()):
            raise ValueError(
                f"{place!r} isn't a place: use an airport or group code (SOF, LON), or a "
                "distance from an airport (VAR+150km)"
            )
        return AirportSpec(self._airports.get(place).iata)

    def resolve_request(self, request: SearchRequest) -> ResolvedLocations:
        """Both sides of a request. Raises LocationOverlapError if they share airports."""
        origins = self.resolve(request.origin)
        destinations = self.resolve(request.destination)
        if shared := origins & destinations:
            raise LocationOverlapError(shared)
        return ResolvedLocations(origins, destinations)
