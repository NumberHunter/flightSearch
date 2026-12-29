"""Searches in words, for the log."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import timedelta

from flightsearch.domain import (
    Airport,
    AirportSpec,
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    FlexibleDates,
    GroupSpec,
    Leg,
    LocationSpec,
    RadiusSpec,
    SearchRequest,
    StayRange,
)

_HOUR = timedelta(hours=1)


def describe_request(request: SearchRequest) -> str:
    """`VAR, SOF to LON, out 2027-02-07 to 2027-02-14, 3-8 nights, direct only`"""
    parts = [
        f"{describe_places(request.origin)} to {describe_places(request.destination)}",
        _dates(request.dates),
        _stops(request),
    ]
    if request.is_round_trip and not request.allow_different_return_airport:
        parts.append("same airports back")
    return ", ".join(parts)


def describe_places(specs: Iterable[LocationSpec]) -> str:
    """As the command line takes them, except for the space after each comma."""
    return ", ".join(_place(spec) for spec in specs)


def why_no_trips(
    legs: Collection[Leg],
    origins: Collection[Airport],
    destinations: Collection[Airport],
    *,
    any_routes: bool,
    round_trip: bool,
) -> str:
    """The first thing that ruled out every trip. `legs` are all the flights found."""
    if not any_routes:
        return "no airline flies this route"
    if not legs:
        return "no flights on these dates"
    if not any(leg.origin in origins for leg in legs):
        return "no flights out on these dates"
    if round_trip and not any(leg.origin in destinations for leg in legs):
        return "no flights back on these dates"
    return "the flights found don't fit together into a trip"


def _place(spec: LocationSpec) -> str:
    match spec:
        case AirportSpec(code=code):
            return code
        case GroupSpec(group=group):
            return group
        case RadiusSpec(code=code, km=km):
            return f"{code}+{km:g}km"


def _dates(dates: DateMode) -> str:
    match dates:
        case ExactDates(outbound=out_day, inbound=in_day):
            back = "one-way" if in_day is None else f"back {in_day}"
            return f"out {out_day}, {back}"
        case FlexibleDates(depart=depart, stay=stay, return_window=return_window):
            parts = [f"out {_window(depart)}"]
            if return_window is not None:
                parts.append(f"back {_window(return_window)}")
            if stay is not None:
                parts.append(_nights(stay))
            if not dates.is_round_trip:
                parts.append("one-way")
            return ", ".join(parts)
        case BeThereOn(target=target, stay=stay, depart=depart):
            out = "" if depart is None else f", out {_window(depart)}"
            return f"there on {target}{out}, {_nights(stay)}"


def _window(window: DateWindow) -> str:
    return str(window.start) if window.length == 1 else f"{window.start} to {window.end}"


def _nights(stay: StayRange) -> str:
    if stay.min_nights == stay.max_nights:
        return f"{stay.min_nights} nights"
    return f"{stay.min_nights}-{stay.max_nights} nights"


def _stops(request: SearchRequest) -> str:
    if request.max_stops == 0:
        return "direct only"
    shortest, longest = request.min_connection / _HOUR, request.max_layover / _HOUR
    overnight = "" if request.allow_overnight_connections else ", not overnight"
    return f"up to {request.max_stops} stop (waits {shortest:g}-{longest:g} h{overnight})"
