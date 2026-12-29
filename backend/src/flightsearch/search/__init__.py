"""Search: the itinerary builder (pure) and the orchestrator that feeds it."""

from flightsearch.search.builder import build_trips, rank_key
from flightsearch.search.constraints import (
    Constraints,
    FetchWindows,
    NoPossibleDatesError,
    compile_constraints,
    fetch_windows,
)
from flightsearch.search.describe import describe_request
from flightsearch.search.hubs import choose_hubs
from flightsearch.search.journeys import build_journeys
from flightsearch.search.orchestrator import (
    AirlineReport,
    AllAirlinesFailedError,
    Orchestrator,
    PastDatesError,
    RefreshFailedError,
    Route,
    SearchResult,
    TooManySearchesError,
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
    "TooManySearchesError",
    "TripTotal",
    "build_journeys",
    "build_trips",
    "choose_hubs",
    "compile_constraints",
    "describe_request",
    "fetch_windows",
    "rank_key",
    "trip_total",
]
