from datetime import date
from decimal import Decimal

from search_helpers import SOF, STN, leg

from flightsearch.domain import ExchangeRates, Journey, Money, Trip
from flightsearch.search import trip_total

RATES = ExchangeRates(date(2026, 12, 1), {"GBP": Decimal("0.80")})
OUT = leg(SOF, STN, "2027-01-05 22:00", "2027-01-05 23:20", "10.00")


def back(price: str | None, currency: str = "EUR") -> Trip:
    flight = leg(STN, SOF, "2027-01-09 06:00", "2027-01-09 11:00", price, currency=currency)
    return Trip(Journey.of(OUT), Journey.of(flight))


def test_converts_what_it_can() -> None:
    total = trip_total(back("8.00", "GBP"), RATES)
    assert total.euros == Money(Decimal("20.00"), "EUR")
    assert (total.unconverted, total.is_estimate, total.check_price) == ((), True, False)


def test_keeps_apart_what_it_cant_convert() -> None:
    total = trip_total(back("900.00", "RSD"), RATES)
    assert total.euros == Money(Decimal("10.00"), "EUR")
    assert total.unconverted == (Money(Decimal("900.00"), "RSD"),)
    assert not total.is_estimate


def test_an_unknown_price_is_flagged_not_counted_as_zero() -> None:
    assert trip_total(back(None), RATES).check_price
    unknown = Trip(Journey.of(leg(SOF, STN, "2027-01-05 22:00", "2027-01-05 23:20", None)))
    assert trip_total(unknown, RATES).euros is None
