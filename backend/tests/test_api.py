"""The HTTP API with fake airlines: no network, no Redis."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fakeredis import FakeAsyncRedis, FakeRedis, FakeServer
from fastapi.testclient import TestClient
from search_helpers import AIRPORTS, BGY, SOF, STN, FakeAirline, leg

from flightsearch.api import create_app
from flightsearch.bootstrap import load_reference_data
from flightsearch.domain import ExchangeRates, Provider
from flightsearch.feedback import MAX_PER_VISITOR, FeedbackBox
from flightsearch.search import Orchestrator

VIE = AIRPORTS.get("VIE")
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
OUT = leg(SOF, STN, "2026-12-05 22:00", "2026-12-05 23:20", "10.00")
BACK = leg(STN, SOF, "2026-12-09 06:00", "2026-12-09 11:00", "8.00", currency="GBP")
EXACT = {"type": "exact", "depart": "2026-12-05", "return": "2026-12-09"}


async def load_rates() -> ExchangeRates:
    return ExchangeRates(date(2026, 12, 1), {"GBP": Decimal("0.80")})


@pytest.fixture
def airline() -> FakeAirline:
    # The legs say "synthetic", so the airline must too for a refresh to find it.
    return FakeAirline([OUT, BACK], provider=Provider.SYNTHETIC)


@pytest.fixture
def redis_server() -> FakeServer:
    return FakeServer()


@pytest.fixture
def client(airline: FakeAirline, redis_server: FakeServer) -> Iterator[TestClient]:
    @asynccontextmanager
    async def open_fake() -> AsyncIterator[Orchestrator]:
        yield Orchestrator([airline], load_reference_data().resolver, load_rates, clock=lambda: NOW)

    @asynccontextmanager
    async def open_fake_box() -> AsyncIterator[FeedbackBox]:
        async with FakeAsyncRedis(server=redis_server) as redis:
            yield FeedbackBox(redis, {"203.0.113.5": "Varna"}.get, clock=lambda: NOW)

    with TestClient(create_app(open_fake, open_fake_box)) as client:
        yield client


def body(dates: dict[str, Any] = EXACT, **overrides: Any) -> dict[str, Any]:
    return {"origin": ["SOF"], "destination": ["LON"], "dates": dates, **overrides}


# --- Searching -------------------------------------------------------------------------


def test_a_search_returns_trips_with_totals(client: TestClient) -> None:
    response = client.post("/searches", json=body())

    assert response.status_code == 200
    result = response.json()
    [trip] = result["trips"]
    assert trip["nights"] == 4
    assert trip["total"] == {
        "euros": {"amount": "20.00", "currency": "EUR"},
        "unconverted": [],
        "is_estimate": True,
        "check_price": False,
    }
    [flight] = trip["inbound"]["legs"]
    assert flight["price"] == {"amount": "8.00", "currency": "GBP"}
    assert flight["departure"] == "2026-12-09T06:00:00Z"
    assert flight["arrival"] == "2026-12-09T11:00:00+02:00"
    assert flight["duration_minutes"] == 180
    [checked] = result["airlines"]
    assert checked["routes"] == [
        {"origin": "SOF", "destination": "STN"},
        {"origin": "STN", "destination": "SOF"},
    ]
    assert not checked["failed"]


def test_a_flexible_search_returns_a_calendar(client: TestClient, airline: FakeAirline) -> None:
    airline.legs.append(leg(STN, SOF, "2026-12-10 06:00", "2026-12-10 11:00", "30.00"))
    window = {"start": "2026-12-01", "end": "2026-12-08"}
    dates = {"type": "flexible", "depart": window, "stay": {"min_nights": 3, "max_nights": 7}}

    calendar = client.post("/searches", json=body(dates)).json()["calendar"]

    [out] = calendar["outbound"]  # shared by both trips, so sent once
    assert out["legs"][0]["origin"] == "SOF"
    assert len(calendar["inbound"]) == 2
    assert calendar["cells"] == [
        {
            "day": "2026-12-05",
            "nights": 4,
            "trips": [{"outbound": 0, "inbound": 0, "euros": "20.00", "is_estimate": True}],
        },
        {
            "day": "2026-12-05",
            "nights": 5,
            "trips": [{"outbound": 0, "inbound": 1, "euros": "40.00", "is_estimate": False}],
        },
    ]


def test_other_searches_have_no_calendar(client: TestClient) -> None:
    assert client.post("/searches", json=body()).json()["calendar"] is None


@pytest.mark.parametrize(
    "dates",
    [
        {"type": "exact", "depart": "2026-12-05"},
        {"type": "flexible", "depart": {"start": "2026-12-05", "end": "2026-12-06"}},
        {
            "type": "flexible",
            "depart": {"start": "2026-12-01", "end": "2026-12-06"},
            "stay": {"min_nights": 3, "max_nights": 5},
            "return": {"start": "2026-12-08", "end": "2026-12-09"},
        },
        {
            "type": "be_there_on",
            "date": "2026-12-07",
            "stay": {"min_nights": 2, "max_nights": 5},
            "depart": {"start": "2026-12-05", "end": "2026-12-06"},
        },
    ],
    ids=["exact one-way", "flexible one-way", "flexible return", "be there on"],
)
def test_every_kind_of_dates(client: TestClient, dates: dict[str, Any]) -> None:
    response = client.post("/searches", json=body(dates))

    assert response.status_code == 200
    assert len(response.json()["trips"]) == 1


def test_a_trip_with_a_stop_can_be_found_and_refreshed(
    client: TestClient, airline: FakeAirline
) -> None:
    airline.legs = [
        leg(SOF, VIE, "2026-12-05 08:00", "2026-12-05 09:20", "10.00"),
        leg(VIE, BGY, "2026-12-05 13:00", "2026-12-05 16:00", "12.00"),
        leg(BGY, VIE, "2026-12-20 13:00", "2026-12-20 14:00", "12.00"),
    ]
    one_way = {"type": "exact", "depart": "2026-12-05"}
    search = body(one_way, destination=["BGY"], max_stops=1, connection={"min_hours": 1.5})

    result = client.post("/searches", json=search).json()

    [trip] = result["trips"]
    assert trip["outbound"]["connections"] == [
        {"airport": "VIE", "duration_minutes": 220, "overnight": False}
    ]
    assert result["connection_airports"] == ["VIE"]
    refreshed = client.post("/trips/refresh", json=trip)
    assert refreshed.status_code == 200
    assert refreshed.json()["trip"]["total"]["euros"]["amount"] == "22.00"


def test_no_trips_is_not_an_error(client: TestClient) -> None:
    response = client.post("/searches", json=body(destination=["MIL"]))

    assert response.status_code == 200
    assert response.json()["trips"] == []


@pytest.mark.parametrize(
    ("search", "message"),
    [
        (body(origin=["XXX"]), "Unknown airport: 'XXX'"),
        (body(origin=["Sofia"]), "isn't a place"),
        (body(origin=[]), "origin: "),
        (body(origin=["LON"]), "are the same"),
        (body({"type": "exact", "depart": "2026-11-01"}), "is in the past"),
        (body({"type": "someday"}), "dates: "),
        (body({**EXACT, "stay": {"min_nights": 1, "max_nights": 2}}), "dates.exact.stay: "),
        (
            body({"type": "flexible", "depart": {"start": "2026-12-05", "end": "2036-12-05"}}),
            "at most 366 days",
        ),
        (body(max_results=1000), "max_results: "),
        (body(max_stops=2), "max_stops: "),
        (body(connection={"min_hours": 5, "max_hours": 4}), "longer than the shortest"),
        (body(max_result=5), "max_result: "),
    ],
)
def test_invalid_searches_are_explained_in_one_sentence(
    client: TestClient, airline: FakeAirline, search: dict[str, Any], message: str
) -> None:
    response = client.post("/searches", json=search)

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert airline.fare_calls == []


def test_every_airline_failing_is_an_error(client: TestClient, airline: FakeAirline) -> None:
    airline.routes_fail = True

    response = client.post("/searches", json=body())

    assert response.status_code == 503
    assert "Synthetic couldn't be checked" in response.json()["detail"]


# --- Refreshing ------------------------------------------------------------------------


def test_a_trip_can_be_sent_back_to_refresh_it(client: TestClient, airline: FakeAirline) -> None:
    [trip] = client.post("/searches", json=body()).json()["trips"]
    airline.legs = [leg(SOF, STN, "2026-12-05 22:00", "2026-12-05 23:20", "15.00"), BACK]

    response = client.post("/trips/refresh", json=trip)

    assert response.status_code == 200
    assert response.json()["trip"]["total"]["euros"]["amount"] == "25.00"
    assert response.json()["warnings"] == []
    assert airline.refreshes == [False, False, True, True]


def test_refresh_errors(client: TestClient, airline: FakeAirline) -> None:
    [trip] = client.post("/searches", json=body()).json()["trips"]
    airline.fares_fail_from = [SOF]
    assert client.post("/trips/refresh", json=trip).status_code == 503

    trip["outbound"]["legs"][0]["origin"] = "XXX"
    response = client.post("/trips/refresh", json=trip)
    assert response.status_code == 422
    assert "XXX" in response.json()["detail"]


# --- The rest --------------------------------------------------------------------------


def test_places_lists_groups_and_airports(client: TestClient) -> None:
    places = client.get("/places").json()

    by_code = {place["code"]: place for place in places}
    assert len(by_code) == len(places)  # BER and OSL are both: only the group is listed
    assert by_code["MIL"]["name"] == "Milan"
    assert by_code["MIL"]["airports"] == ["BGY", "LIN", "MXP"]
    assert by_code["BER"]["type"] == "group"
    assert by_code["VAR"]["type"] == "airport"
    assert by_code["VAR"]["country_code"] == "BG"


def test_health_and_docs(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/openapi.json").status_code == 200


# --- Feedback --------------------------------------------------------------------------


def test_feedback_is_saved(client: TestClient, redis_server: FakeServer) -> None:
    response = client.post(
        "/feedback",
        json={"message": "  Чудесно!  ", "name": " Ana "},
        headers={"X-Real-IP": "203.0.113.5"},
    )

    assert response.status_code == 201
    redis = FakeRedis(server=redis_server, decode_responses=True)
    [key] = redis.keys("feedback:*")
    assert json.loads(redis.get(key) or "") == {
        "sent_at": "2026-12-01T12:00:00+00:00",
        "name": "Ana",
        "city": "Varna",
        "message": "Чудесно!",
    }


@pytest.mark.parametrize(
    "feedback", [{"message": "  "}, {"message": "x" * 2001}, {"message": "x", "name": "x" * 101}]
)
def test_empty_or_too_long_feedback_is_rejected(
    client: TestClient, feedback: dict[str, str]
) -> None:
    assert client.post("/feedback", json=feedback).status_code == 422


def test_one_visitor_cannot_flood_the_feedback(client: TestClient) -> None:
    def send(ip: str) -> int:
        body = {"message": "hi"}
        response = client.post("/feedback", json=body, headers={"X-Real-IP": ip})
        return int(response.status_code)

    assert [send("203.0.113.5") for _ in range(MAX_PER_VISITOR + 1)] == [201] * 5 + [429]
    assert send("203.0.113.6") == 201


def test_feedback_says_so_when_it_cannot_be_saved(
    client: TestClient, redis_server: FakeServer
) -> None:
    redis_server.connected = False

    response = client.post("/feedback", json={"message": "hi"})

    assert response.status_code == 503
    assert "couldn't be saved" in response.json()["detail"]


# --- The log ---------------------------------------------------------------------------


def test_a_search_logs_what_was_asked_and_found(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, "flightsearch"):
        search_id = client.post("/searches", json=body()).json()["search_id"]

    assert search_id
    line = caplog.messages[-1]
    assert "SOF to LON, out 2026-12-05, back 2026-12-09, direct only" in line
    assert "1 trip from 20.00 EUR" in line
    assert getattr(caplog.records[-1], "fields")["trips"] == 1  # noqa: B009


def test_an_empty_search_logs_why(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, "flightsearch"):
        client.post("/searches", json=body(destination=["VIE"]))
    assert "no trips, no airline flies this route" in caplog.messages[-1]


def test_a_failed_search_logs_the_search_and_returns_its_id(
    client: TestClient, airline: FakeAirline, caplog: pytest.LogCaptureFixture
) -> None:
    airline.routes_fail = True
    response = client.post("/searches", json=body())

    assert response.json()["search_id"]
    assert caplog.records[-1].levelname == "ERROR"
    assert "POST /searches failed (503)" in caplog.messages[-1]
    assert "(search: SOF to LON, out 2026-12-05" in caplog.messages[-1]


def test_invalid_requests_are_logged_with_their_reason(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = client.post("/searches", json=body(origin=["XXX"]))
    assert response.json()["search_id"]
    assert caplog.records[-1].levelname == "WARNING"
    assert "XXX" in caplog.messages[-1]

    client.post("/searches", json=body(max_stops=2))
    assert "max_stops" in caplog.messages[-1]

    assert client.get("/nowhere").json() == {"detail": "Not Found"}
    assert "GET /nowhere failed (404)" in caplog.messages[-1]


def test_a_bug_still_answers_with_the_search_id(
    client: TestClient, airline: FakeAirline, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(origin: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr(airline, "get_routes", broken)
    quiet = TestClient(client.app, raise_server_exceptions=False)
    response = quiet.post("/searches", json=body())

    assert response.status_code == 500
    assert response.json()["search_id"]
    assert "a bug" not in response.text


def test_the_log_never_has_the_visitors_address_name_or_message(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    message = {"message": "Secret words", "name": "Maria"}
    with caplog.at_level(logging.INFO):
        client.post("/feedback", json=message, headers={"X-Real-IP": "203.0.113.5"})
        client.post("/feedback", json={**message, "message": "Secret words" * 500})

    assert "Feedback saved as feedback:" in caplog.text
    assert "POST /feedback failed (422)" in caplog.text
    for private in ("Secret", "Maria", "203.0.113.5", "Varna"):
        assert private not in caplog.text


def test_a_refresh_logs_the_flights_and_price(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    [trip] = client.post("/searches", json=body()).json()["trips"]
    with caplog.at_level(logging.INFO, "flightsearch"):
        client.post("/trips/refresh", json=trip)
    assert "Synthetic SOF-STN 2026-12-05 22:00" in caplog.messages[-1]
    assert "now 20.00 EUR" in caplog.messages[-1]
