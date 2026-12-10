import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from flightsearch.domain import Airport, Leg, Money, PriceConfidence, Provider
from flightsearch.providers import ProviderResponseError
from flightsearch.providers.easyjet import (
    booking_url,
    extract_valid_routes,
    parse_lowest_daily_fares,
    parse_routes,
)
from flightsearch.reference import InMemoryAirportRepository

FIXTURES = Path(__file__).parent / "fixtures" / "easyjet"
AIRPORTS = InMemoryAirportRepository.load_default()
SOF, LGW, BOJ, MAN, VAR = (AIRPORTS.get(code) for code in ("SOF", "LGW", "BOJ", "MAN", "VAR"))
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 10)


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


SOF_LGW = load("lowest_daily_fares_SOF_LGW.json")
VALID_ROUTES = load("homepage_routes_en.json")["validRoutes"]


def fare(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "flightNumber": "8852",
        "departureAirport": "SOF",
        "arrivalAirport": "LGW",
        "arrivalCountry": "GBR",
        "outboundPrice": 122.99,
        "returnPrice": 136.06,
        "departureDateTime": "2026-12-06T22:05:00",
        "arrivalDateTime": "2026-12-06T23:35:00",
        "serviceError": None,
    }
    entry.update(overrides)
    return entry


def parse(
    payload: Any, origin: Airport = SOF, destination: Airport = LGW, currency: str = "EUR"
) -> list[Leg]:
    return parse_lowest_daily_fares(
        payload, origin=origin, destination=destination, currency=currency, fetched_at=NOW
    )


# --- parse_lowest_daily_fares ----------------------------------------------------------


def test_parses_the_cheapest_flight_of_each_day() -> None:
    legs = parse(SOF_LGW)

    assert len(legs) == 101
    first = legs[0]
    assert first.provider is Provider.EASYJET
    assert first.airline == "U2"
    assert first.flight_number == "U28852"
    assert (first.origin, first.destination) == (SOF, LGW)
    assert first.departure == datetime(2026, 12, 6, 22, 5, tzinfo=SOF.timezone)
    assert first.arrival == datetime(2026, 12, 6, 23, 35, tzinfo=LGW.timezone)
    assert first.duration == timedelta(hours=3, minutes=30)
    assert first.price == Money(Decimal("122.99"), "EUR")
    assert first.price_confidence is PriceConfidence.EXACT
    assert first.fetched_at == NOW
    assert first.booking_url == booking_url(SOF, LGW, date(2026, 12, 6))


def test_uses_the_one_way_price_not_the_return_price() -> None:
    leg = parse([fare(outboundPrice=47.49, returnPrice=41.0)])[0]

    assert leg.price == Money(Decimal("47.49"), "EUR")


def test_prices_are_in_the_requested_currency() -> None:
    assert parse([fare()], currency="USD")[0].price == Money(Decimal("122.99"), "USD")


def test_overnight_arrival_keeps_its_own_date() -> None:
    legs = parse(load("lowest_daily_fares_BOJ_MAN.json"), BOJ, MAN)

    overnight = next(leg for leg in legs if leg.departure.date() == date(2027, 7, 1))
    assert overnight.arrival == datetime(2027, 7, 2, 0, 5, tzinfo=MAN.timezone)
    assert len(legs) == 52


def test_the_reverse_direction_parses_too() -> None:
    legs = parse(load("lowest_daily_fares_LGW_SOF.json"), LGW, SOF)

    assert legs
    assert all(leg.departure.tzinfo == LGW.timezone for leg in legs)


def test_a_route_easyjet_does_not_fly_is_empty() -> None:
    assert parse(load("lowest_daily_fares_VAR_LGW.json"), VAR, LGW) == []


def test_skips_days_for_other_airports() -> None:
    assert parse([fare(arrivalAirport="LTN")]) == []


@pytest.mark.parametrize("price", [None, 0, 0.0])
def test_a_missing_or_zero_price_is_unknown(price: Any) -> None:
    leg = parse([fare(outboundPrice=price)])[0]

    assert leg.price is None
    assert leg.price_confidence is PriceConfidence.CHECK


def test_an_integer_price_is_read() -> None:
    assert parse([fare(outboundPrice=48)])[0].price == Money(Decimal("48"), "EUR")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "JSON list"),
        (["x"], "each day"),
        ([fare(serviceError="Something broke")], "reported an error"),
        ([fare(outboundPrice="47.49")], "should be a number"),
        ([fare(outboundPrice=True)], "should be a number"),
        ([fare(outboundPrice=float("nan"))], "invalid price"),
        ([fare(flightNumber="U28852")], "flightNumber"),
        ([fare(flightNumber=None)], "flightNumber"),
        ([fare(departureDateTime=None)], "departureDateTime"),
        ([fare(arrivalDateTime="soon")], "not a date-time"),
        ([fare(arrivalDateTime="2026-12-06T19:00:00")], "not after departure"),
    ],
)
def test_unexpected_shapes_raise(payload: Any, message: str) -> None:
    with pytest.raises(ProviderResponseError, match=message):
        parse(payload)


def test_booking_url() -> None:
    assert booking_url(SOF, LGW, date(2026, 12, 19)) == (
        "https://www.easyjet.com/deeplink?lang=EN&dep=SOF&dest=LGW&dd=2026-12-19"
        "&apax=1&cpax=0&ipax=0&isOneWay=on"
    )


# --- extract_valid_routes --------------------------------------------------------------


def homepage(next_data: str) -> str:
    return (
        "<html><head></head><body><div id='__next'></div>"
        f'<script id="__NEXT_DATA__" type="application/json">{next_data}</script>'
        "</body></html>"
    )


def test_extracts_the_valid_routes_from_the_homepage() -> None:
    data = {"props": {"pageProps": {"validRoutes": {"SOF": [{"airportCode": "LGW"}]}}}}

    assert extract_valid_routes(homepage(json.dumps(data))) == {"SOF": [{"airportCode": "LGW"}]}


@pytest.mark.parametrize(
    ("html", "message"),
    [
        ("<html></html>", "no __NEXT_DATA__"),
        (homepage("{not json"), "valid JSON"),
        (homepage('{"props": {}}'), "validRoutes"),
        (homepage("[]"), "validRoutes"),
    ],
)
def test_a_changed_homepage_raises(html: str, message: str) -> None:
    with pytest.raises(ProviderResponseError, match=message):
        extract_valid_routes(html)


# --- parse_routes ----------------------------------------------------------------------


def test_parses_direct_routes_from_sofia() -> None:
    # SOF keeps its full list in the fixture, connections and city groups included.
    assert parse_routes(VALID_ROUTES, origin=SOF, today=TODAY) == ["LGW", "MAN", "ORY"]


def test_keeps_seasonal_routes_that_have_not_started() -> None:
    # BOJ-BRS runs from 2027-05-28.
    assert parse_routes(VALID_ROUTES, origin=BOJ, today=TODAY) == ["BER", "BRS", "LGW", "MAN"]


def test_leaves_out_routes_that_have_ended() -> None:
    # SOF-ORY runs until 2027-01-30.
    assert "ORY" in parse_routes(VALID_ROUTES, origin=SOF, today=date(2027, 1, 30))
    assert "ORY" not in parse_routes(VALID_ROUTES, origin=SOF, today=date(2027, 1, 31))


def test_an_airport_with_no_easyjet_routes_is_empty() -> None:
    assert parse_routes(VALID_ROUTES, origin=VAR, today=TODAY) == []


def test_a_route_without_an_end_date_is_kept() -> None:
    routes = {"SOF": [{"airportCode": "LGW", "isWorldwide": False}]}

    assert parse_routes(routes, origin=SOF, today=TODAY) == ["LGW"]


@pytest.mark.parametrize(
    "routes",
    [
        [],
        {"SOF": {}},
        {"SOF": [{}]},
        {"SOF": [{"airportCode": "LGW", "endDate": 20270425}]},
        {"SOF": [{"airportCode": "LGW", "endDate": "never"}]},
    ],
)
def test_unexpected_route_shapes_raise(routes: Any) -> None:
    with pytest.raises(ProviderResponseError):
        parse_routes(routes, origin=SOF, today=TODAY)
