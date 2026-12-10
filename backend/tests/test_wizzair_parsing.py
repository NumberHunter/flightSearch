import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from flightsearch.domain import Airport, Leg, Money, PriceConfidence, Provider
from flightsearch.providers import ProviderResponseError
from flightsearch.providers.wizzair import (
    booking_url,
    parse_flight_durations,
    parse_routes,
    parse_timetable,
)
from flightsearch.providers.wizzair.parsing import timetable_has_flights, validation_codes
from flightsearch.reference import InMemoryAirportRepository

FIXTURES = Path(__file__).parent / "fixtures" / "wizzair"
AIRPORTS = InMemoryAirportRepository.load_default()
VAR, BGY, LTN, LGW, SOF = (AIRPORTS.get(code) for code in ("VAR", "BGY", "LTN", "LGW", "SOF"))
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


VAR_BGY = load("timetable_VAR_BGY_2027-02-01_2027-03-14.json")
LTN_SOF = load("timetable_LTN_SOF_and_SOF_LTN_2026-12-07_2027-01-17.json")
MAP = load("map.json")


def day(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "departureStation": "VAR",
        "arrivalStation": "BGY",
        "departureDate": "2027-02-04T19:55:00",
        "price": {"amount": 22.99, "currencyCode": "EUR"},
        "priceType": "price",
        "departureDates": [{"date": "2027-02-04T19:55:00", "isCheapestOfTheDay": True}],
    }
    entry.update(overrides)
    return entry


def parse(
    payload: Any,
    origin: Airport = VAR,
    destination: Airport = BGY,
    *,
    duration: timedelta = timedelta(minutes=155),
    every_flight: bool = False,
) -> list[Leg]:
    return parse_timetable(
        payload,
        origin=origin,
        destination=destination,
        duration=duration,
        fetched_at=NOW,
        every_flight=every_flight,
    )


# --- parse_timetable -------------------------------------------------------------------


def test_parses_the_cheapest_flight_of_each_day() -> None:
    legs = parse(VAR_BGY)

    assert len(legs) == 14
    first = legs[0]
    assert first.provider is Provider.WIZZAIR
    assert first.airline is None
    assert first.flight_number is None
    assert (first.origin, first.destination) == (VAR, BGY)
    assert first.departure == datetime(2027, 2, 4, 19, 55, tzinfo=VAR.timezone)
    assert first.price == Money(Decimal("22.99"), "EUR")
    assert first.price_confidence is PriceConfidence.EXACT
    assert first.fetched_at == NOW
    assert first.booking_url == booking_url(VAR, BGY, date(2027, 2, 4))


def test_arrival_is_departure_plus_duration_in_the_destination_zone() -> None:
    leg = parse(VAR_BGY)[0]

    # 19:55 in Varna (UTC+2) is 17:55 UTC; plus 2 h 35 is 20:30 UTC, 21:30 in Bergamo.
    assert leg.arrival == datetime(2027, 2, 4, 21, 30, tzinfo=BGY.timezone)
    assert leg.arrival.utcoffset() == timedelta(hours=1)


def test_arrival_respects_daylight_saving() -> None:
    # Europe moves its clocks forward at 01:00 UTC on 2027-03-28.
    payload = {"outboundFlights": [day(departureDate="2027-03-28T02:30:00", departureDates=[])]}

    leg = parse(payload, duration=timedelta(hours=2))[0]

    # 02:30 in Varna (still UTC+2) is 00:30 UTC; plus 2 h is 02:30 UTC,
    # which is 04:30 in Bergamo (now UTC+2).
    assert leg.arrival == datetime(2027, 3, 28, 4, 30, tzinfo=BGY.timezone)
    assert leg.arrival.utcoffset() == timedelta(hours=2)


def test_keeps_the_currency_wizz_air_quotes() -> None:
    legs = parse(LTN_SOF, LTN, SOF, duration=timedelta(minutes=200))

    assert {leg.price.currency for leg in legs if leg.price} == {"GBP"}
    assert legs[0].price == Money(Decimal("108.99"), "GBP")


def test_check_price_days_have_no_price() -> None:
    legs = parse(LTN_SOF, LTN, SOF, duration=timedelta(minutes=200))

    assert len(legs) == 41
    check = next(leg for leg in legs if leg.departure.date() == date(2026, 12, 16))
    assert check.price is None  # the response says 0.0, which isn't free
    assert check.price_confidence is PriceConfidence.CHECK


def test_every_flight_lists_each_departure_with_only_the_cheapest_priced() -> None:
    legs = parse(LTN_SOF, LTN, SOF, duration=timedelta(minutes=200), every_flight=True)

    first_day = [leg for leg in legs if leg.departure.date() == date(2026, 12, 7)]
    assert [leg.departure.time().isoformat() for leg in first_day] == ["08:15:00", "21:35:00"]
    assert first_day[0].price == Money(Decimal("108.99"), "GBP")
    assert first_day[1].price is None
    assert first_day[1].price_confidence is PriceConfidence.CHECK

    expected = sum(
        len({d["departureDate"]} | {item["date"] for item in d["departureDates"]})
        for d in LTN_SOF["outboundFlights"]
    )
    assert len(legs) == expected > 41


def test_skips_days_for_other_airports() -> None:
    # Asked for VAR-LGW, Wizz Air answered with VAR-LTN.
    payload = load("timetable_VAR_LGW_substitutes_LTN.json")

    assert parse(payload, VAR, LGW) == []
    assert not timetable_has_flights(payload, origin=VAR, destination=LGW)
    assert timetable_has_flights(payload, origin=VAR, destination=LTN)


def test_a_city_code_answer_is_read_for_the_airport() -> None:
    # Asked for VAR-MIL, Wizz Air answered with VAR-BGY.
    assert len(parse(load("timetable_VAR_MIL_group.json"))) == 8


def test_ignores_the_return_flights() -> None:
    assert parse(LTN_SOF, SOF, LTN, duration=timedelta(minutes=200)) == []


def test_no_outbound_flights_means_no_legs() -> None:
    assert parse({"outboundFlights": None}) == []
    assert parse({}) == []


def test_a_zero_price_is_unknown() -> None:
    payload = {"outboundFlights": [day(price={"amount": 0.0, "currencyCode": "EUR"})]}

    leg = parse(payload)[0]
    assert leg.price is None
    assert leg.price_confidence is PriceConfidence.CHECK


def test_no_departure_dates_falls_back_to_the_cheapest() -> None:
    payload = {"outboundFlights": [day(departureDates=None)]}

    assert len(parse(payload, every_flight=True)) == 1


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "JSON object"),
        ({"outboundFlights": {}}, "should be a list"),
        ({"outboundFlights": ["x"]}, "each day"),
        ({"outboundFlights": [day(priceType="mystery")]}, "unknown priceType"),
        ({"outboundFlights": [day(price=None)]}, "'price' should be an object"),
        ({"outboundFlights": [day(price={"amount": "lots", "currencyCode": "EUR"})]}, "invalid"),
        ({"outboundFlights": [day(price={"amount": True, "currencyCode": "EUR"})]}, "number"),
        ({"outboundFlights": [day(price={"amount": 1})]}, "currency code"),
        ({"outboundFlights": [day(departureDate=None)]}, "departureDate"),
        ({"outboundFlights": [day(departureDate="soon")]}, "not a date-time"),
    ],
)
def test_unexpected_shapes_raise(payload: Any, message: str) -> None:
    with pytest.raises(ProviderResponseError, match=message):
        parse(payload)


@pytest.mark.parametrize("listed", ["x", ["x"]])
def test_unexpected_departure_dates_raise(listed: Any) -> None:
    with pytest.raises(ProviderResponseError, match="departureDates"):
        parse({"outboundFlights": [day(departureDates=listed)]}, every_flight=True)


def test_duration_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        parse(VAR_BGY, duration=timedelta(0))


# --- validation codes and booking links ------------------------------------------------


def test_reads_validation_codes() -> None:
    assert validation_codes(load("timetable_VAR_MAD_no_route.json")) == ["InvalidMarket"]
    assert validation_codes(load("timetable_error_range_too_long.json")) == ["InvalidTimeDateRange"]
    assert validation_codes(None) == []
    assert validation_codes({"validationCodes": "x"}) == []


def test_booking_url() -> None:
    assert booking_url(VAR, BGY, date(2027, 2, 4)) == (
        "https://www.wizzair.com/en-gb/booking/select-flight/VAR/BGY/2027-02-04/null/1/0/0/null"
    )


# --- parse_flight_durations ------------------------------------------------------------


def test_parses_flight_durations() -> None:
    durations = parse_flight_durations(load("smart_search_from_VAR.json"), origin=VAR)

    assert len(durations) == 20
    assert durations["BGY"] == timedelta(minutes=155)
    assert durations["LTN"] == timedelta(minutes=225)


def smart_item(**flight: Any) -> dict[str, Any]:
    base = {"departureStation": "VAR", "arrivalStation": "BGY", "flightDurationMinutes": 155}
    return {"outboundFlight": base | flight}


def test_durations_skip_missing_values_and_other_origins() -> None:
    payload = {
        "items": [
            smart_item(arrivalStation="LTN", flightDurationMinutes=None),
            smart_item(departureStation="SOF", arrivalStation="LTN"),
            smart_item(),
        ]
    }

    assert parse_flight_durations(payload, origin=VAR) == {"BGY": timedelta(minutes=155)}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"items": ["x"]},
        {"items": [{"outboundFlight": None}]},
        {"items": [smart_item(arrivalStation=None)]},
        {"items": [smart_item(flightDurationMinutes=0)]},
        {"items": [smart_item(flightDurationMinutes="155")]},
    ],
)
def test_unexpected_smart_search_shapes_raise(payload: Any) -> None:
    with pytest.raises(ProviderResponseError):
        parse_flight_durations(payload, origin=VAR)


# --- parse_routes ----------------------------------------------------------------------


@pytest.mark.parametrize(("code", "count"), [("VAR", 26), ("SOF", 41), ("BOJ", 7), ("PDV", 2)])
def test_parses_routes_from_bulgaria(code: str, count: int) -> None:
    routes = parse_routes(MAP, origin=AIRPORTS.get(code))

    assert len(routes) == count
    assert routes == sorted(routes)


def test_routes_leave_out_city_groups() -> None:
    routes = parse_routes(MAP, origin=VAR)

    assert "BGY" in routes
    assert "MIL" not in routes
    assert "LON" not in routes


def test_routes_leave_out_indirect_connections() -> None:
    payload = {
        "cities": [
            {
                "iata": "VAR",
                "connections": [
                    {"iata": "BGY", "isDirectFlight": True},
                    {"iata": "LTN", "isDirectFlight": False},
                ],
            }
        ]
    }

    assert parse_routes(payload, origin=VAR) == ["BGY"]


def test_an_airport_wizz_air_does_not_serve_has_no_routes() -> None:
    assert parse_routes(MAP, origin=AIRPORTS.get("DUB")) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"cities": [{"name": "nowhere"}]},
        {"cities": [{"iata": "VAR"}]},
        {"cities": [{"iata": "VAR", "connections": [{}]}]},
    ],
)
def test_unexpected_map_shapes_raise(payload: Any) -> None:
    with pytest.raises(ProviderResponseError):
        parse_routes(payload, origin=VAR)
