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
    Route,
    SearchResult,
    UnsupportedSearchError,
)

__all__ = [
    "AirlineReport",
    "AllAirlinesFailedError",
    "Constraints",
    "FetchWindows",
    "NoPossibleDatesError",
    "Orchestrator",
    "PastDatesError",
    "Route",
    "SearchResult",
    "UnsupportedSearchError",
    "build_journeys",
    "build_trips",
    "compile_constraints",
    "fetch_windows",
    "rank_key",
]
