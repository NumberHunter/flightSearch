import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from flightsearch.cache.serialization import (
    CacheDataError,
    dump_legs,
    dump_network,
    dump_rates,
    dump_routes,
    load_legs,
    load_network,
    load_rates,
    load_routes,
)
from flightsearch.domain import ExchangeRates, Leg, Money, PriceConfidence, Provider
from flightsearch.reference import InMemoryAirportRepository

AIRPORTS = InMemoryAirportRepository.load_default()
SOF, LTN = AIRPORTS.get("SOF"), AIRPORTS.get("LTN")
NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


PRICE = Money(Decimal("24.99"), "EUR")


def leg(price: Money | None = PRICE) -> Leg:
    departure = datetime(2027, 1, 21, 16, 55, tzinfo=SOF.timezone)
    return Leg(
        provider=Provider.WIZZAIR,
        airline=None,
        flight_number=None,
        origin=SOF,
        destination=LTN,
        departure=departure,
        arrival=(departure + timedelta(minutes=215)).astimezone(LTN.timezone),
        price=price,
        price_confidence=PriceConfidence.EXACT if price else PriceConfidence.CHECK,
        booking_url="https://www.wizzair.com/en-gb/booking/select-flight/SOF/LTN/2027-01-21/null/1/0/0/null",
        fetched_at=NOW,
    )


def test_legs_round_trip() -> None:
    legs = [leg(), leg(price=None)]

    assert load_legs(dump_legs(legs), AIRPORTS) == legs


def test_round_tripped_legs_keep_airport_time_zones() -> None:
    loaded = load_legs(dump_legs([leg()]), AIRPORTS)[0]

    assert loaded.departure.tzinfo == SOF.timezone
    assert loaded.arrival.tzinfo == LTN.timezone


def test_prices_stay_exact() -> None:
    data = json.loads(dump_legs([leg(Money(Decimal("0.10"), "GBP"))]))

    assert data[0]["price"] == {"amount": "0.10", "currency": "GBP"}


def test_no_legs_is_an_empty_day() -> None:
    assert load_legs(dump_legs([]), AIRPORTS) == []


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"{}",
        b"[1]",
        b'[{"origin": "SOF"}]',
        dump_legs([leg()]).replace(b'"SOF"', b'"XXX"'),  # an airport no longer known
        dump_legs([leg()]).replace(b'"24.99"', b'"lots"'),
    ],
)
def test_unreadable_legs_raise(data: bytes) -> None:
    with pytest.raises(CacheDataError):
        load_legs(data, AIRPORTS)


def test_routes_and_networks_round_trip() -> None:
    assert load_routes(dump_routes(["LGW", "MAN"])) == ["LGW", "MAN"]
    network = {"SOF": ["LTN"], "VAR": []}
    assert load_network(dump_network(network)) == network


@pytest.mark.parametrize("data", [b"{}", b"[1]"])
def test_unreadable_routes_raise(data: bytes) -> None:
    with pytest.raises(CacheDataError):
        load_routes(data)


def test_unreadable_network_raises() -> None:
    with pytest.raises(CacheDataError):
        load_network(b'{"SOF": [1]}')


def test_rates_round_trip() -> None:
    rates = ExchangeRates(date(2026, 12, 11), {"GBP": Decimal("0.83413"), "HUF": Decimal("369.65")})

    assert load_rates(dump_rates(rates)) == rates


@pytest.mark.parametrize(
    "data", [b"[]", b'{"as_of": "2026-12-11"}', b'{"as_of": "x", "per_euro": {}}']
)
def test_unreadable_rates_raise(data: bytes) -> None:
    with pytest.raises(CacheDataError):
        load_rates(data)
