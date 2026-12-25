"""Shared test helpers for the search package: airports, legs and requests."""

from collections.abc import Sequence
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
from flightsearch.providers import ProviderUnavailableError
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


class FakeAirline:
    """Serves whatever legs it's given, and flies exactly the routes they use."""

    def __init__(
        self,
        legs: Sequence[Leg] = (),
        *,
        provider: Provider = Provider.RYANAIR,
        other_flights: Sequence[Leg] = (),
        lists_every_flight: bool = True,
        routes_fail: bool = False,
        fares_fail_from: Sequence[Airport] = (),
    ) -> None:
        self.legs = list(legs)
        self.provider = provider
        self.other_flights = list(other_flights)
        self.lists_every_flight = lists_every_flight
        self.routes_fail = routes_fail
        self.fares_fail_from = fares_fail_from
        self.fare_calls: list[tuple[str, str, date, date]] = []
        self.refreshes: list[bool] = []
        self.flight_calls: list[tuple[str, str, date]] = []

    async def get_routes(self, origin: Airport) -> list[str]:
        if self.routes_fail:
            raise ProviderUnavailableError(self.provider, "routes down")
        return sorted({leg.destination.iata for leg in self.legs if leg.origin == origin})

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = "EUR",
        *,
        refresh: bool = False,
    ) -> list[Leg]:
        self.fare_calls.append((origin.iata, destination.iata, date_from, date_to))
        self.refreshes.append(refresh)
        if origin in self.fares_fail_from:
            raise ProviderUnavailableError(self.provider, "fares down")
        return [
            leg
            for leg in self.legs
            if (leg.origin, leg.destination) == (origin, destination)
            and date_from <= leg.departure.date() <= date_to
        ]

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        self.flight_calls.append((origin.iata, destination.iata, day))
        return self.other_flights
