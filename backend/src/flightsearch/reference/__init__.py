"""Reference data: airports, airport groups, resolving locations, and exchange rates.

The route network comes later.
"""

from flightsearch.reference.airports import (
    AirportDataError,
    AirportRepository,
    InMemoryAirportRepository,
    UnknownAirportError,
)
from flightsearch.reference.exchange_rates import (
    ExchangeRateError,
    fetch_ecb_rates,
    parse_ecb_daily,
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
    "ExchangeRateError",
    "InMemoryAirportGroupRepository",
    "InMemoryAirportRepository",
    "LocationOverlapError",
    "LocationResolver",
    "ResolvedLocations",
    "UnknownAirportError",
    "UnknownGroupError",
    "fetch_ecb_rates",
    "parse_ecb_daily",
]
