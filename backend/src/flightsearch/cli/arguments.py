"""Turning command-line text into the domain's date types. Errors are ValueErrors."""

from __future__ import annotations

import re
from datetime import date, timedelta

from flightsearch.domain import (
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    FlexibleDates,
    StayRange,
)

_HOURS = re.compile(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)")
_STAY = re.compile(r"(\d+)(?:-(\d+))?")


def parse_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text!r} isn't a date like 2027-01-31") from None


def parse_window(text: str) -> DateWindow:
    """A day (2027-01-05), or a range including both ends (2027-01-05:2027-01-20)."""
    start, separator, end = text.partition(":")
    return DateWindow(parse_day(start), parse_day(end if separator else start))


def parse_stay(text: str) -> StayRange:
    """Nights at the destination: 3-7, or 5 for exactly five."""
    match = _STAY.fullmatch(text)
    if match is None:
        raise ValueError(f"{text!r} isn't a number of nights like 3-7 or 5")
    return StayRange(int(match[1]), int(match[2] or match[1]))


def parse_connection(text: str) -> tuple[timedelta, timedelta]:
    """The shortest and longest wait between flights, in hours: 2-24, or 1.5-6."""
    match = _HOURS.fullmatch(text)
    if match is None:
        raise ValueError(f"{text!r} isn't a range of hours like 2-24")
    return timedelta(hours=float(match[1])), timedelta(hours=float(match[2]))


def build_dates(
    depart: str | None, return_: str | None, stay: str | None, be_there: str | None
) -> DateMode:
    """The date mode the options describe."""
    stay_range = parse_stay(stay) if stay is not None else None
    if be_there is not None:
        if return_ is not None:
            raise ValueError("--return can't be used with --be-there; use --stay instead")
        if stay_range is None:
            raise ValueError("--be-there also needs --stay, e.g. --stay 2-5")
        window = parse_window(depart) if depart is not None else None
        return BeThereOn(parse_day(be_there), stay_range, window)

    if depart is None:
        raise ValueError("Say when to go, with --depart or --be-there")
    depart_window = parse_window(depart)
    return_window = parse_window(return_) if return_ is not None else None
    if (
        stay_range is None
        and depart_window.length == 1
        and (return_window is None or return_window.length == 1)
    ):
        return ExactDates(
            depart_window.start, return_window.start if return_window is not None else None
        )
    return FlexibleDates(depart_window, stay_range, return_window)
