from datetime import date, timedelta

import pytest
from search_helpers import BGY, SOF, daily, request

from flightsearch.domain import (
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    FlexibleDates,
    Journey,
    StayRange,
)
from flightsearch.search import (
    FetchWindows,
    NoPossibleDatesError,
    compile_constraints,
    fetch_windows,
)
from flightsearch.search.constraints import arrival_day_offset, onward_window


def d(day: int, month: int = 12) -> date:
    return date(2026, month, day)


def window(start: date, end: date) -> DateWindow:
    return DateWindow(start, end)


# --- fetch_windows ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        (ExactDates(d(10)), FetchWindows(window(d(10), d(10)), None)),
        (ExactDates(d(10), d(15)), FetchWindows(window(d(10), d(10)), window(d(15), d(15)))),
        (FlexibleDates(window(d(1), d(20))), FetchWindows(window(d(1), d(20)), None)),
        (
            # Earliest: leave on the 1st, 3 nights. Latest: leave on the 20th, land on
            # the 21st after midnight, 7 nights.
            FlexibleDates(window(d(1), d(20)), StayRange(3, 7)),
            FetchWindows(window(d(1), d(20)), window(d(4), d(28))),
        ),
        (
            FlexibleDates(window(d(1), d(20)), StayRange(3, 7), window(d(10), d(31))),
            FetchWindows(window(d(1), d(20)), window(d(10), d(28))),
        ),
        (
            FlexibleDates(window(d(1), d(5)), return_window=window(d(3), d(9))),
            FetchWindows(window(d(1), d(5)), window(d(3), d(9))),
        ),
        (
            # Arrive between the 6th and the 9th; leave as early as the 5th for an
            # overnight flight; return between the 11th and the 14th.
            BeThereOn(d(10), StayRange(2, 5)),
            FetchWindows(window(d(5), d(9)), window(d(11), d(14))),
        ),
        (
            BeThereOn(d(10), StayRange(2, 5), window(d(7), d(8))),
            FetchWindows(window(d(7), d(8)), window(d(11), d(14))),
        ),
        (
            BeThereOn(d(10), StayRange(4, 10), window(d(1), d(6))),
            FetchWindows(window(d(1), d(6)), window(d(11), d(17))),
        ),
    ],
)
def test_fetch_windows(dates: DateMode, expected: FetchWindows) -> None:
    assert fetch_windows(dates) == expected


def test_be_there_on_departure_window_too_early_for_the_stay() -> None:
    # Leaving by the 2nd means 18+ nights before a return after the 20th.
    with pytest.raises(NoPossibleDatesError, match="outbound"):
        fetch_windows(BeThereOn(d(20), StayRange(2, 5), window(d(1), d(2))))


def test_flexible_return_window_out_of_reach_of_the_stay() -> None:
    with pytest.raises(NoPossibleDatesError, match="return"):
        fetch_windows(FlexibleDates(window(d(1), d(5)), StayRange(3, 4), window(d(20), d(25))))


# Every journey these legs can form, for checking constraints against fetch windows:
# a midday flight and a past-midnight one each day, both ways, for two months.
LAST = date(2027, 1, 31)
ALL_LEGS = [
    *daily(SOF, BGY, d(1, 11), LAST),
    *daily(SOF, BGY, d(1, 11), LAST, "23:20", "00:25"),
    *daily(BGY, SOF, d(1, 11), LAST, "13:00", "16:10"),
    *daily(BGY, SOF, d(1, 11), LAST, "22:30", "01:40"),
]
OUT = [Journey.of(leg) for leg in ALL_LEGS if leg.origin == SOF]
BACK = [Journey.of(leg) for leg in ALL_LEGS if leg.origin == BGY]


@pytest.mark.parametrize(
    "dates",
    [
        ExactDates(d(10), d(15)),
        FlexibleDates(window(d(1), d(20)), StayRange(3, 7)),
        FlexibleDates(window(d(1), d(20)), StayRange(0, 2), window(d(10), d(31))),
        FlexibleDates(window(d(5), d(9)), return_window=window(d(3), d(12))),
        BeThereOn(d(10), StayRange(2, 5)),
        BeThereOn(d(10), StayRange(3, 9), window(d(2), d(7))),
    ],
)
def test_every_accepted_trip_departs_inside_the_fetch_windows(dates: DateMode) -> None:
    constraints = compile_constraints(request(dates))
    windows = fetch_windows(dates)
    assert windows.inbound is not None

    pairs = [
        (out, back)
        for out in OUT
        if constraints.accepts_outbound(out)
        for back in BACK
        if constraints.accepts_inbound(back) and constraints.accepts_pair(out, back)
    ]
    assert pairs  # the check below means nothing if no trip matched
    for out, back in pairs:
        assert out.departure.date() in windows.outbound
        assert back.departure.date() in windows.inbound


@pytest.mark.parametrize(
    "dates",
    [
        FlexibleDates(window(d(1), d(20)), StayRange(3, 7)),
        BeThereOn(d(10), StayRange(2, 5)),
    ],
)
def test_fetch_windows_are_as_tight_as_possible(dates: DateMode) -> None:
    # Each window edge is the departure date of some accepted trip: fetching less would
    # miss trips.
    constraints = compile_constraints(request(dates))
    windows = fetch_windows(dates)
    assert windows.inbound is not None
    pairs = [
        (out, back)
        for out in OUT
        for back in BACK
        if constraints.accepts_outbound(out)
        and constraints.accepts_inbound(back)
        and constraints.accepts_pair(out, back)
    ]
    out_days = {out.departure.date() for out, _ in pairs}
    back_days = {back.departure.date() for _, back in pairs}
    assert (min(out_days), max(out_days)) == (windows.outbound.start, windows.outbound.end)
    assert (min(back_days), max(back_days)) == (windows.inbound.start, windows.inbound.end)


# --- compile_constraints ---------------------------------------------------------------


def test_one_way_has_no_return_checks() -> None:
    constraints = compile_constraints(request(FlexibleDates(window(d(1), d(20)))))
    assert not constraints.round_trip
    assert constraints.inbound == ()
    assert constraints.pair == ()


def test_round_trips_always_check_the_return_leaves_after_arrival() -> None:
    constraints = compile_constraints(request(ExactDates(d(10), d(10))))
    out = Journey.of(daily(SOF, BGY, d(10), d(10), "11:30", "12:35")[0])
    early = Journey.of(daily(BGY, SOF, d(10), d(10), "09:00", "12:10")[0])
    late = Journey.of(daily(BGY, SOF, d(10), d(10), "19:00", "22:10")[0])
    assert not constraints.accepts_pair(out, early)
    assert constraints.accepts_pair(out, late)


def test_be_there_on_checks_arrival_not_departure() -> None:
    constraints = compile_constraints(request(BeThereOn(d(15), StayRange(2, 5))))
    overnight = Journey.of(daily(SOF, BGY, d(14), d(14), "23:20", "00:25")[0])
    afternoon = Journey.of(daily(SOF, BGY, d(14), d(14), "13:35", "14:40")[0])
    assert not constraints.accepts_outbound(overnight)  # lands on the 15th
    assert constraints.accepts_outbound(afternoon)


# --- With a stop -----------------------------------------------------------------------


def test_a_journey_with_a_stop_can_arrive_days_later() -> None:
    dates = FlexibleDates(window(d(1), d(5)), StayRange(3, 4))
    assert arrival_day_offset(request(dates)) == 1
    # Lands past midnight, waits up to a day, and the second flight lands past midnight.
    offset = arrival_day_offset(request(dates, max_stops=1))
    assert offset == 3
    assert fetch_windows(dates, offset) == FetchWindows(window(d(1), d(5)), window(d(4), d(12)))


def test_onward_flights_can_leave_after_the_window() -> None:
    first = window(d(5), d(7))
    assert onward_window(first, timedelta(hours=24)) == window(d(5), d(9))
    assert onward_window(first, timedelta(hours=24), arrive_before=d(8)) == window(d(5), d(7))
    assert onward_window(first, timedelta(hours=24), arrive_before=d(5)) is None
