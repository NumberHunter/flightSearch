"""Date modes as constraints on journeys, and the dates to fetch for them.

Every date mode compiles to the same three lists of checks (outbound, inbound, pair),
so the itinerary builder has one pairing loop for all of them. `fetch_windows` is the
inverse: the departure dates whose fares the orchestrator must fetch so that every
trip the checks could accept is found. Both live here so they can't drift apart.

All date checks use local dates: outbound departure at the origin, outbound arrival
and return departure at the destination, as `Trip.nights` does.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from flightsearch.domain import (
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    FlexibleDates,
    Journey,
    SearchRequest,
    StayRange,
    nights_between,
)
from flightsearch.domain.search_request import BE_THERE_MIN_NIGHTS

JourneyCheck = Callable[[Journey], bool]
PairCheck = Callable[[Journey, Journey], bool]

# How many days after its departure date a flight can arrive, in local dates: the same
# day or, past midnight, the next. A journey with a stop can take longer; see
# `arrival_day_offset`.
MAX_ARRIVAL_DAY_OFFSET = 1


class NoPossibleDatesError(ValueError):
    """The date mode's settings rule out every trip, so there is nothing to fetch."""


@dataclass(frozen=True, slots=True)
class Constraints:
    """The checks a search's journeys and trips must pass."""

    outbound: tuple[JourneyCheck, ...]
    inbound: tuple[JourneyCheck, ...]
    pair: tuple[PairCheck, ...]
    round_trip: bool

    def accepts_outbound(self, journey: Journey) -> bool:
        return all(check(journey) for check in self.outbound)

    def accepts_inbound(self, journey: Journey) -> bool:
        return all(check(journey) for check in self.inbound)

    def accepts_pair(self, outbound: Journey, inbound: Journey) -> bool:
        return all(check(outbound, inbound) for check in self.pair)


# --- Building blocks -------------------------------------------------------------------


def departs_on(day: date) -> JourneyCheck:
    return lambda journey: journey.departure.date() == day


def departs_within(window: DateWindow) -> JourneyCheck:
    return lambda journey: journey.departure.date() in window


def departs_after(day: date) -> JourneyCheck:
    return lambda journey: journey.departure.date() > day


def arrives_before(day: date) -> JourneyCheck:
    return lambda journey: journey.arrival.date() < day


def stay_within(stay: StayRange) -> PairCheck:
    return lambda outbound, inbound: nights_between(outbound, inbound) in stay


def returns_after_arrival(outbound: Journey, inbound: Journey) -> bool:
    """The return leaves after the outbound lands. `Trip` rejects anything else."""
    return inbound.departure > outbound.arrival


def same_airports(outbound: Journey, inbound: Journey) -> bool:
    """Home from the airport you landed at, back to the one you left from."""
    return inbound.origin == outbound.destination and inbound.destination == outbound.origin


# --- Compiling a request ---------------------------------------------------------------


def compile_constraints(request: SearchRequest) -> Constraints:
    outbound: list[JourneyCheck] = []
    inbound: list[JourneyCheck] = []
    pair: list[PairCheck] = []

    match request.dates:
        case ExactDates(outbound=out_day, inbound=in_day):
            outbound.append(departs_on(out_day))
            if in_day is not None:
                inbound.append(departs_on(in_day))
        case FlexibleDates(depart=depart, stay=stay, return_window=return_window):
            outbound.append(departs_within(depart))
            if return_window is not None:
                inbound.append(departs_within(return_window))
            if stay is not None:
                pair.append(stay_within(stay))
        case BeThereOn(target=target, stay=stay, depart=depart):
            outbound.append(arrives_before(target))
            if depart is not None:
                outbound.append(departs_within(depart))
            inbound.append(departs_after(target))
            pair.append(stay_within(stay))

    round_trip = request.dates.is_round_trip
    if round_trip:
        pair.append(returns_after_arrival)
        if not request.allow_different_return_airport:
            pair.append(same_airports)

    return Constraints(tuple(outbound), tuple(inbound), tuple(pair), round_trip)


# --- What to fetch ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FetchWindows:
    """Departure dates to fetch fares for: outbound legs, and return legs if any."""

    outbound: DateWindow
    inbound: DateWindow | None


def arrival_day_offset(request: SearchRequest) -> int:
    """How many days after its departure date a journey can arrive, in local dates."""
    if request.max_stops == 0:
        return MAX_ARRIVAL_DAY_OFFSET
    return _onward_day_offset(request.max_layover) + MAX_ARRIVAL_DAY_OFFSET


def onward_window(
    first: DateWindow, max_layover: timedelta, *, arrive_before: date | None = None
) -> DateWindow | None:
    """Days a connecting flight can leave, for journeys that leave within `first`.

    None if that would always be too late to arrive before `arrive_before`.
    """
    end = first.end + _days(_onward_day_offset(max_layover))
    if arrive_before is not None:
        end = min(end, arrive_before - _days(1))
    return DateWindow(first.start, end) if end >= first.start else None


def _onward_day_offset(max_layover: timedelta) -> int:
    """The first flight can land the next day, and the wait can add more."""
    return MAX_ARRIVAL_DAY_OFFSET + math.ceil(max_layover / timedelta(days=1))


def fetch_windows(dates: DateMode, arrival_days: int = MAX_ARRIVAL_DAY_OFFSET) -> FetchWindows:
    """The smallest date ranges that contain every trip `compile_constraints` accepts.

    `arrival_days` is the request's `arrival_day_offset`. The ranges are for each
    journey's departure; `onward_window` gives the days for its second flight.

    Raises NoPossibleDatesError if the settings leave no possible dates.
    """
    match dates:
        case ExactDates(outbound=out_day, inbound=in_day):
            return FetchWindows(
                DateWindow.single(out_day), None if in_day is None else DateWindow.single(in_day)
            )
        case FlexibleDates():
            return FetchWindows(dates.depart, _flexible_return_window(dates, arrival_days))
        case BeThereOn():
            return _be_there_on_windows(dates, arrival_days)


def _flexible_return_window(dates: FlexibleDates, arrival_days: int) -> DateWindow | None:
    stay, return_window = dates.stay, dates.return_window
    if stay is None and return_window is None:
        return None  # one-way
    start = dates.depart.start
    end: date | None = None
    if stay is not None:
        # nights = return date - arrival date, and arrival is 0..arrival_days days
        # after departure.
        start = dates.depart.start + _days(stay.min_nights)
        end = dates.depart.end + _days(arrival_days + stay.max_nights)
    if return_window is not None:
        start = max(start, return_window.start)
        end = return_window.end if end is None else min(end, return_window.end)
    if end is None:  # unreachable: one of the two is set
        return None
    return _window(start, end, "return")


def _be_there_on_windows(dates: BeThereOn, arrival_days: int) -> FetchWindows:
    target, stay = dates.target, dates.stay
    min_nights = max(stay.min_nights, BE_THERE_MIN_NIGHTS)
    # Arrival is on target-1 at the latest; with at most max_nights before a return on
    # target+1 at the earliest, arrival is on target+1-max_nights at the earliest.
    # Departure can be up to `arrival_days` days before arrival.
    out_start = target + _days(1 - stay.max_nights - arrival_days)
    out_end = target - _days(1)
    # The return leaves after the target, and at most max_nights after the latest arrival.
    in_start = target + _days(1)
    in_end = target + _days(stay.max_nights - 1)
    if dates.depart is not None:
        out_start = max(out_start, dates.depart.start)
        out_end = min(out_end, dates.depart.end)
        in_start = max(in_start, out_start + _days(min_nights))
        in_end = min(in_end, out_end + _days(arrival_days + stay.max_nights))
    return FetchWindows(
        _window(out_start, out_end, "outbound"), _window(in_start, in_end, "return")
    )


def _days(count: int) -> timedelta:
    return timedelta(days=count)


def _window(start: date, end: date, direction: str) -> DateWindow:
    if end < start:
        raise NoPossibleDatesError(
            f"No {direction} date can satisfy this search "
            f"(it would have to be between {start.isoformat()} and {end.isoformat()})"
        )
    return DateWindow(start, end)
