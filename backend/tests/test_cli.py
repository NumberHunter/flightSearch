"""The command line, with the orchestrator replaced by a fake: no network, no Redis."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from search_helpers import BGY, FETCHED_AT, SOF, STN, leg
from typer.testing import CliRunner

from flightsearch import cli
from flightsearch.cli.arguments import build_dates
from flightsearch.cli.output import format_age, format_result, format_total
from flightsearch.domain import (
    AirportSpec,
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    ExchangeRates,
    FlexibleDates,
    GroupSpec,
    Journey,
    Leg,
    Provider,
    SearchRequest,
    StayRange,
    Trip,
)
from flightsearch.search import AirlineReport, AllAirlinesFailedError, Route, SearchResult

RATES = ExchangeRates(date(2026, 12, 1), {"GBP": Decimal("0.80")})
NOW = FETCHED_AT + timedelta(minutes=5)

OUT = leg(SOF, STN, "2027-01-05 22:00", "2027-01-05 23:20", "10.00")
LATE = leg(SOF, BGY, "2027-01-05 23:20", "2027-01-06 00:25", "10.00")
BACK_GBP = leg(STN, SOF, "2027-01-09 06:00", "2027-01-09 11:00", "8.00", currency="GBP")
BACK_RSD = leg(STN, SOF, "2027-01-09 06:00", "2027-01-09 11:00", "900.00", currency="RSD")
BACK_UNKNOWN = leg(STN, SOF, "2027-01-09 06:00", "2027-01-09 11:00", None)


def trip(out: Leg, back: Leg | None = None) -> Trip:
    return Trip(Journey.of(out), None if back is None else Journey.of(back))


def result(
    *trips: Trip,
    routes: tuple[Route, ...] = (Route(SOF, STN),),
    failed: bool = False,
    warnings: tuple[str, ...] = (),
) -> SearchResult:
    report = AirlineReport(Provider.RYANAIR, routes, 3, 3 if failed else 0, failed, 0.5)
    return SearchResult(trips, warnings, (report,), RATES, 1.23)


# --- Dates -----------------------------------------------------------------------------

JAN = DateWindow(date(2027, 1, 1), date(2027, 1, 31))
FIFTH = DateWindow.single(date(2027, 1, 5))


@pytest.mark.parametrize(
    ("depart", "return_", "stay", "be_there", "expected"),
    [
        ("2027-01-05", None, None, None, ExactDates(date(2027, 1, 5))),
        ("2027-01-05", "2027-01-09", None, None, ExactDates(date(2027, 1, 5), date(2027, 1, 9))),
        ("2027-01-01:2027-01-31", None, None, None, FlexibleDates(JAN)),
        ("2027-01-01:2027-01-31", None, "3-7", None, FlexibleDates(JAN, StayRange(3, 7))),
        ("2027-01-05", None, "4", None, FlexibleDates(FIFTH, StayRange(4, 4))),
        (
            "2027-01-05",
            "2027-01-01:2027-01-31",
            None,
            None,
            FlexibleDates(FIFTH, return_window=JAN),
        ),
        (None, None, "2-5", "2027-01-23", BeThereOn(date(2027, 1, 23), StayRange(2, 5))),
        (
            "2027-01-01:2027-01-31",
            None,
            "2-5",
            "2027-01-23",
            BeThereOn(date(2027, 1, 23), StayRange(2, 5), JAN),
        ),
    ],
)
def test_options_choose_the_date_mode(
    depart: str | None,
    return_: str | None,
    stay: str | None,
    be_there: str | None,
    expected: DateMode,
) -> None:
    assert build_dates(depart, return_, stay, be_there) == expected


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ((None, None, None, None), "Say when to go"),
        (("5 January", None, None, None), "isn't a date"),
        (("2027-01-05:", None, None, None), "isn't a date"),
        (("2027-01-31:2027-01-01", None, None, None), "before it starts"),
        (("2027-01-05", None, "a week", None), "number of nights"),
        (("2027-01-05", None, "7-3", None), "less than min_nights"),
        ((None, None, None, "2027-01-23"), "also needs --stay"),
        ((None, "2027-01-25", "2-5", "2027-01-23"), "--return can't be used"),
    ],
)
def test_bad_date_options_are_explained(options: tuple[Any, ...], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build_dates(*options)


# --- Output ----------------------------------------------------------------------------


def test_shows_each_flight_with_its_price() -> None:
    text = format_result(result(trip(OUT, BACK_GBP)), now=NOW)

    assert "1. about 20.00 EUR, 4 nights, checked 5 min ago" in text
    assert "Out   Tue 05 Jan 2027  22:00 SOF -> 23:20 STN  Synthetic  10.00 EUR" in text
    assert "Back  Sat 09 Jan 2027  06:00 STN -> 11:00 SOF  Synthetic  8.00 GBP" in text
    assert "your card's rate will differ" in text
    assert "Checked Ryanair (1 route) in 1.2 s." in text


def test_shows_the_wait_at_a_stop() -> None:
    onward = leg(STN, BGY, "2027-01-06 09:00", "2027-01-06 12:00", "12.00")
    text = format_result(result(Trip(Journey.of(OUT, onward))), now=NOW)

    assert "1. 22.00 EUR, 1 stop, checked 5 min ago" in text
    assert "wait 9 h 40 min in STN, overnight" in text
    assert text.count("Out ") == 1
    assert "separate tickets" in text


def test_marks_an_arrival_after_midnight() -> None:
    assert "23:20 SOF -> 00:25 (+1 day) BGY" in format_result(result(trip(LATE)), now=NOW)


@pytest.mark.parametrize(
    ("back", "total"),
    [
        (None, "10.00 EUR"),
        (BACK_GBP, "about 20.00 EUR"),
        (BACK_RSD, "10.00 EUR + 900.00 RSD"),
        (BACK_UNKNOWN, "10.00 EUR + check price"),
    ],
)
def test_totals_never_hide_what_isnt_known(back: Leg | None, total: str) -> None:
    assert format_total(trip(OUT, back), RATES) == total


def test_a_total_without_rates_or_any_price() -> None:
    assert format_total(trip(OUT, BACK_GBP), None) == "10.00 EUR + 8.00 GBP"
    unknown = leg(SOF, STN, "2027-01-05 22:00", "2027-01-05 23:20", None)
    assert format_total(trip(unknown), RATES) == "check price"


@pytest.mark.parametrize(
    ("empty", "message"),
    [
        (result(), "none that fit these dates"),
        (result(routes=()), "none of the airlines flies direct"),
        (result(routes=(), failed=True), "airlines that could be checked"),
    ],
)
def test_no_trips_says_why(empty: SearchResult, message: str) -> None:
    assert message in format_result(empty, now=NOW)


@pytest.mark.parametrize(
    ("age", "text"),
    [
        (timedelta(seconds=30), "just now"),
        (timedelta(minutes=59), "59 min ago"),
        (timedelta(hours=2, minutes=50), "2 h ago"),
    ],
)
def test_ages(age: timedelta, text: str) -> None:
    assert format_age(age) == text


# --- The command -----------------------------------------------------------------------


class FakeOrchestrator:
    def __init__(self) -> None:
        self.requests: list[SearchRequest] = []
        self.outcome: SearchResult | Exception = result(trip(OUT))

    async def search(self, request: SearchRequest) -> SearchResult:
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture
def orchestrator(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOrchestrator]:
    fake = FakeOrchestrator()

    @asynccontextmanager
    async def open_fake(settings: object) -> AsyncIterator[FakeOrchestrator]:
        yield fake

    monkeypatch.setattr(cli, "open_orchestrator", open_fake)
    monkeypatch.setenv("WIZZAIR_API_VERSION", "30.1.0")
    yield fake
    # The command configures logging for its own process; put it back for other tests.
    logger = logging.getLogger("flightsearch")
    logger.handlers, logger.propagate = [], True
    for name in ("", ".search.orchestrator", ".providers.http"):
        logging.getLogger(f"flightsearch{name}").setLevel(logging.NOTSET)


def run(*args: str) -> Any:
    return CliRunner().invoke(cli.app, ["search", *args])


def test_builds_the_request(orchestrator: FakeOrchestrator) -> None:
    outcome = run(
        "VAR,SOF", "lon", "--depart", "2027-01-01:2027-01-31", "--stay", "3-7",
        "--same-airports", "--results", "5",
    )  # fmt: skip

    assert outcome.exit_code == 0
    [request] = orchestrator.requests
    assert request.origin == (AirportSpec("VAR"), AirportSpec("SOF"))
    assert request.destination == (GroupSpec("LON"),)
    assert request.dates == FlexibleDates(JAN, StayRange(3, 7))
    assert not request.allow_different_return_airport
    assert request.max_results == 5


def test_stop_options(orchestrator: FakeOrchestrator) -> None:
    options = ("--stops", "1", "--connection", "1.5-6", "--no-overnight")
    assert run("SOF", "LON", "--depart", "2027-01-05", *options).exit_code == 0
    [search] = orchestrator.requests
    assert search.max_stops == 1
    assert search.min_connection == timedelta(minutes=90)
    assert search.max_layover == timedelta(hours=6)
    assert not search.allow_overnight_connections


def test_shows_30_trips_unless_told_otherwise(orchestrator: FakeOrchestrator) -> None:
    run("SOF", "STN", "--depart", "2027-01-05")

    assert orchestrator.requests[0].max_results == 30


def test_links_can_be_hidden(orchestrator: FakeOrchestrator) -> None:
    linked = Leg(
        **{name: getattr(OUT, name) for name in OUT.__slots__ if name != "booking_url"},
        booking_url="https://example.com/book",
    )
    orchestrator.outcome = result(trip(linked))

    assert "https://example.com/book" in run("SOF", "STN", "--depart", "2027-01-05").stdout
    hidden = run("SOF", "STN", "--depart", "2027-01-05", "--no-links")
    assert "https://" not in hidden.stdout


def test_warnings_go_to_stderr(orchestrator: FakeOrchestrator) -> None:
    orchestrator.outcome = result(trip(OUT), warnings=("Wizz Air couldn't be checked.",))

    outcome = run("SOF", "STN", "--depart", "2027-01-05")

    assert outcome.exit_code == 0
    assert "Warning: Wizz Air couldn't be checked." in outcome.stderr
    assert "Warning" not in outcome.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("SOF", "STN"), "Say when to go"),
        (("SOF", "XXX", "--depart", "2027-01-05"), "Unknown airport: 'XXX'"),
        (("Sofia", "STN", "--depart", "2027-01-05"), "isn't a place"),
        (("SOF", "SOF", "--depart", "2027-01-05"), "are the same"),
    ],
)
def test_mistakes_are_explained_without_searching(
    orchestrator: FakeOrchestrator, args: tuple[str, ...], message: str
) -> None:
    outcome = run(*args)

    assert outcome.exit_code == 2
    assert message in outcome.stderr
    assert orchestrator.requests == []


def test_a_bad_setting_is_explained(
    orchestrator: FakeOrchestrator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WIZZAIR_API_VERSION", "latest")

    outcome = run("SOF", "STN", "--depart", "2027-01-05")

    assert outcome.exit_code == 2
    assert "Invalid setting: wizzair_api_version" in outcome.stderr


def test_every_airline_failing_exits_with_an_error(orchestrator: FakeOrchestrator) -> None:
    orchestrator.outcome = AllAirlinesFailedError(["Ryanair couldn't be checked."])

    outcome = run("SOF", "STN", "--depart", "2027-01-05")

    assert outcome.exit_code == 1
    assert "Ryanair couldn't be checked." in outcome.stderr


def test_a_missing_cache_is_mentioned_once() -> None:
    once = cli._CacheDownOnce()
    records = [
        logging.LogRecord("x", logging.WARNING, "", 0, message, None, None)
        for message in ("Cache unavailable (a)", "Cache unavailable (b)", "Something else")
    ]

    assert [once.filter(record) for record in records] == [True, False, True]
    assert "docker compose up -d" in records[0].getMessage()
