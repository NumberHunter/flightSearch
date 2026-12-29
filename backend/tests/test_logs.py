"""The log: its format, search IDs, and what each search, refresh and failure says."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from search_helpers import BGY, SOF, STN, VAR, leg, request

from flightsearch.domain import (
    AirportSpec,
    BeThereOn,
    DateMode,
    DateWindow,
    ExactDates,
    FlexibleDates,
    GroupSpec,
    Provider,
    RadiusSpec,
    StayRange,
)
from flightsearch.logs import (
    JsonFormatter,
    TextFormatter,
    count_saved_lookups,
    current_search_id,
    fields,
    note_saved_lookup,
    set_up_server_logging,
    start_search_id,
)
from flightsearch.search.describe import describe_request, why_no_trips


def record(message: str, level: int = logging.INFO, **extra: Any) -> logging.LogRecord:
    return logging.getLogger("flightsearch.x").makeRecord(
        "flightsearch.x", level, "", 0, message, (), None, extra=extra
    )


# --- Format ----------------------------------------------------------------------------


async def test_json_lines_carry_the_level_fields_and_search_id() -> None:
    search_id = start_search_id()

    line = JsonFormatter().format(record("Two\nlines", logging.WARNING, **fields(trips=3)))

    assert "\n" not in line
    assert json.loads(line) == {
        "trips": 3,
        "level": "warn",
        "message": f"[{search_id}] Two\nlines",
        "logger": "flightsearch.x",
        "search_id": search_id,
    }


async def test_lines_outside_a_search_have_no_id() -> None:
    assert json.loads(JsonFormatter().format(record("Started"))) == {
        "level": "info",
        "message": "Started",
        "logger": "flightsearch.x",
    }
    assert TextFormatter().format(record("Started")).endswith(" INFO Started")


def test_json_keeps_a_traceback_on_the_same_line() -> None:
    failed = record("Failed", logging.ERROR)
    try:
        raise RuntimeError("a bug")
    except RuntimeError as exc:
        failed.exc_info = (RuntimeError, exc, exc.__traceback__)

    line = JsonFormatter().format(failed)

    assert "\n" not in line
    assert json.loads(line)["level"] == "error"
    assert "RuntimeError: a bug" in json.loads(line)["message"]


async def test_each_task_has_its_own_id_and_passes_it_on() -> None:
    async def current() -> str | None:
        await asyncio.sleep(0)
        return current_search_id()

    async def one_search() -> tuple[str, str | None]:
        return start_search_id(), await asyncio.create_task(current())

    (first, first_seen), (second, second_seen) = await asyncio.gather(
        asyncio.create_task(one_search()), asyncio.create_task(one_search())
    )

    assert first == first_seen
    assert second == second_seen
    assert first != second


async def test_counting_saved_lookups() -> None:
    note_saved_lookup(Provider.RYANAIR)  # nobody is counting
    counter = count_saved_lookups()
    note_saved_lookup(Provider.RYANAIR)
    await asyncio.create_task(_note(Provider.EASYJET))
    assert counter == {Provider.RYANAIR: 1, Provider.EASYJET: 1}


async def _note(provider: Provider) -> None:
    note_saved_lookup(provider)


@pytest.fixture
def restore_logging() -> Iterator[None]:
    loggers = [logging.getLogger(name) for name in (None, "flightsearch", "uvicorn")]
    before = [(logger, logger.handlers, logger.level) for logger in loggers]
    yield
    for logger, handlers, level in before:
        logger.handlers = handlers
        logger.setLevel(level)


def test_the_server_logs_to_stdout_and_leaves_out_other_libraries_details(
    restore_logging: None, capsys: pytest.CaptureFixture[str]
) -> None:
    set_up_server_logging("json")
    logging.getLogger("flightsearch.search").info("a search")
    logging.getLogger("uvicorn.error").info("started")
    logging.getLogger("httpx").info("GET https://example.com")

    out, err = capsys.readouterr()
    assert [json.loads(line)["message"] for line in out.splitlines()] == ["a search", "started"]
    assert err == ""


# --- Describing a search ---------------------------------------------------------------

DAY = date(2027, 2, 7)
WEEK = DateWindow(DAY, date(2027, 2, 14))


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        (ExactDates(DAY), "out 2027-02-07, one-way"),
        (ExactDates(DAY, date(2027, 2, 9)), "out 2027-02-07, back 2027-02-09"),
        (FlexibleDates(WEEK), "out 2027-02-07 to 2027-02-14, one-way"),
        (FlexibleDates(WEEK, StayRange(3, 8)), "out 2027-02-07 to 2027-02-14, 3-8 nights"),
        (
            FlexibleDates(DateWindow.single(DAY), StayRange(3, 3), WEEK),
            "out 2027-02-07, back 2027-02-07 to 2027-02-14, 3 nights",
        ),
        (BeThereOn(DAY, StayRange(2, 4)), "there on 2027-02-07, 2-4 nights"),
    ],
)
def test_dates_in_words(dates: DateMode, expected: str) -> None:
    text = describe_request(request(dates))
    assert text.endswith(f", {expected}, direct only")


def test_places_and_options_in_words() -> None:
    text = describe_request(
        request(
            ExactDates(DAY, date(2027, 2, 9)),
            origin=(RadiusSpec("VAR", 150), AirportSpec("SOF")),
            destination=(GroupSpec("LON"),),
            max_stops=1,
            max_layover=timedelta(hours=12),
            allow_overnight_connections=False,
            allow_different_return_airport=False,
        )
    )
    assert text == (
        "VAR+150km, SOF to LON, out 2027-02-07, back 2027-02-09, "
        "up to 1 stop (waits 2-12 h, not overnight), same airports back"
    )


def test_why_a_search_found_nothing() -> None:
    out = leg(SOF, STN, "2026-12-05 22:00", "2026-12-05 23:20", "10.00")
    back = leg(STN, SOF, "2026-12-09 06:00", "2026-12-09 11:00", "8.00")

    def why(*legs: Any, any_routes: bool = True, round_trip: bool = True) -> str:
        return why_no_trips(
            legs, {SOF, VAR}, {STN, BGY}, any_routes=any_routes, round_trip=round_trip
        )

    assert why(any_routes=False) == "no airline flies this route"
    assert why() == "no flights on these dates"
    assert why(back) == "no flights out on these dates"
    assert why(out) == "no flights back on these dates"
    assert "fit together" in why(out, back)
    assert "fit together" in why(out, round_trip=False)
