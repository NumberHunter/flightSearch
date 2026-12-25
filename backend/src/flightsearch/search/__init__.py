"""Search: the itinerary builder (pure) and the orchestrator that feeds it."""

from flightsearch.search.builder import build_trips, rank_key
from flightsearch.search.constraints import (
    Constraints,
    FetchWindows,
    NoPossibleDatesError,
    compile_constraints,
    fetch_windows,
)
from flightsearch.search.journeys import build_journeys
from flightsearch.search.orchestrator import (
    AirlineReport,
    AllAirlinesFailedError,
    Orchestrator,
    PastDatesError,
    RefreshFailedError,
    Route,
    SearchResult,
    UnsupportedSearchError,
)
from flightsearch.search.refresh import FlightRef, RefreshedTrip
from flightsearch.search.totals import TripTotal, trip_total

__all__ = [
    "AirlineReport",
    "AllAirlinesFailedError",
    "Constraints",
    "FetchWindows",
    "FlightRef",
    "NoPossibleDatesError",
    "Orchestrator",
    "PastDatesError",
    "RefreshFailedError",
    "RefreshedTrip",
    "Route",
    "SearchResult",
    "TripTotal",
    "UnsupportedSearchError",
    "build_journeys",
    "build_trips",
    "compile_constraints",
    "fetch_windows",
    "rank_key",
    "trip_total",
]
