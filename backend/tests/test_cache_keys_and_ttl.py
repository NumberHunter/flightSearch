from datetime import date, timedelta

import pytest

from flightsearch.cache.keys import lookup_key, network_key, routes_key, unit_key
from flightsearch.cache.ttl import ROUTES_TTL, flight_ttl
from flightsearch.domain import Provider
from flightsearch.providers import LookupKind
from flightsearch.reference import InMemoryAirportRepository

AIRPORTS = InMemoryAirportRepository.load_default()
SOF, STN = AIRPORTS.get("SOF"), AIRPORTS.get("STN")
TODAY = date(2026, 12, 12)


def test_lookup_key_has_one_key_per_route_per_day() -> None:
    key = lookup_key(LookupKind.FARES, Provider.RYANAIR, SOF, STN, "EUR", date(2027, 1, 21))

    assert key == "v1:fares:ryanair:SOF:STN:EUR:2027-01-21"


def test_flights_keys_are_separate_from_fares_keys() -> None:
    day = date(2027, 1, 21)

    assert lookup_key(LookupKind.FLIGHTS, Provider.WIZZAIR, SOF, STN, "native", day) == (
        "v1:flights:wizzair:SOF:STN:native:2027-01-21"
    )


def test_other_keys() -> None:
    unit = unit_key(
        LookupKind.FARES,
        Provider.RYANAIR,
        SOF,
        STN,
        "EUR",
        date(2027, 1, 1),
        date(2027, 1, 31),
    )

    assert unit == "v1:unit:fares:ryanair:SOF:STN:EUR:2027-01-01:2027-01-31"
    assert routes_key(Provider.RYANAIR, SOF) == "v1:routes:ryanair:SOF"
    assert network_key(Provider.EASYJET) == "v1:network:easyjet"


@pytest.mark.parametrize(
    ("days_until", "ttl"),
    [
        (-1, timedelta(minutes=15)),
        (0, timedelta(minutes=15)),
        (3, timedelta(minutes=15)),
        (4, timedelta(minutes=30)),
        (7, timedelta(minutes=30)),
        (8, timedelta(minutes=90)),
        (30, timedelta(minutes=90)),
        (31, timedelta(hours=6)),
        (90, timedelta(hours=6)),
        (91, timedelta(hours=12)),
        (300, timedelta(hours=12)),
    ],
)
def test_flight_ttl_by_days_until_departure(days_until: int, ttl: timedelta) -> None:
    assert flight_ttl(TODAY + timedelta(days=days_until), TODAY) == ttl


def test_routes_last_a_day() -> None:
    assert timedelta(hours=24) == ROUTES_TTL
