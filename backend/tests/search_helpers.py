"""Shared test helpers for the search package: airports, legs and requests."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from flightsearch.domain import (
    Airport,
    AirportSpec,
    DateMode,
    Leg,
    Money,
    PriceConfidence,
    Provider,
    SearchRequest,
)
from flightsearch.reference import InMemoryAirportRepository

AIRPORTS = InMemoryAirportRepository.load_default()
SOF = AIRPORTS.get("SOF")
VAR = AIRPORTS.get("VAR")
BGY = AIRPORTS.get("BGY")
MXP = AIRPORTS.get("MXP")
STN = AIRPORTS.get("STN")
FETCHED_AT = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


def leg(
    origin: Airport,
    destination: Airport,
    departure: str,
    arrival: str,
    price: str | None = "20.00",
    *,
    currency: str = "EUR",
    confidence: PriceConfidence | None = None,
) -> Leg:
    """A leg from local times like "2026-12-01 11:30", priced in `currency`."""
    if confidence is None:
        confidence = PriceConfidence.EXACT if price is not None else PriceConfidence.CHECK
    return Leg(
        provider=Provider.SYNTHETIC,
        airline="FR",
        flight_number=None,
        origin=origin,
        destination=destination,
        departure=datetime.fromisoformat(departure).replace(tzinfo=origin.timezone),
        arrival=datetime.fromisoformat(arrival).replace(tzinfo=destination.timezone),
        price=None if price is None else Money(Decimal(price), currency),
        price_confidence=confidence,
        booking_url=None,
        fetched_at=FETCHED_AT,
    )


def daily(
    origin: Airport,
    destination: Airport,
    first: date,
    last: date,
    departs: str = "11:30",
    arrives: str = "12:35",
    price: str = "20.00",
) -> list[Leg]:
    """One leg per day from `first` to `last`. An arrival before departure is next-day."""
    legs = []
    day = first
    while day <= last:
        arrival_day = day if arrives > departs else date.fromordinal(day.toordinal() + 1)
        legs.append(leg(origin, destination, f"{day} {departs}", f"{arrival_day} {arrives}", price))
        day = date.fromordinal(day.toordinal() + 1)
    return legs


def request(dates: DateMode, **overrides: Any) -> SearchRequest:
    fields: dict[str, Any] = {
        "origin": (AirportSpec("SOF"),),
        "destination": (AirportSpec("BGY"),),
        "dates": dates,
    }
    fields.update(overrides)
    return SearchRequest(**fields)
