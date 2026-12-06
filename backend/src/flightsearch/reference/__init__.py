"""Reference data: airports, airport groups, and resolving locations to airports.

The route network comes later.
"""

from flightsearch.reference.airports import (
    AirportDataError,
    AirportRepository,
    InMemoryAirportRepository,
    UnknownAirportError,
)
from flightsearch.reference.groups import (
    AirportGroupRepository,
    InMemoryAirportGroupRepository,
    UnknownGroupError,
)
from flightsearch.reference.locations import (
    LocationOverlapError,
    LocationResolver,
    ResolvedLocations,
)

__all__ = [
    "AirportDataError",
    "AirportGroupRepository",
    "AirportRepository",
    "InMemoryAirportGroupRepository",
    "InMemoryAirportRepository",
    "LocationOverlapError",
    "LocationResolver",
    "ResolvedLocations",
    "UnknownAirportError",
    "UnknownGroupError",
]
