"""Wizz Air adapter."""

from flightsearch.providers.wizzair.parsing import (
    booking_url,
    parse_flight_durations,
    parse_route_network,
    parse_routes,
    parse_timetable,
)
from flightsearch.providers.wizzair.provider import WizzAirProvider

__all__ = [
    "WizzAirProvider",
    "booking_url",
    "parse_flight_durations",
    "parse_route_network",
    "parse_routes",
    "parse_timetable",
]
