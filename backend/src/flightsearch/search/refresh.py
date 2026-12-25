"""Fresh prices for the flights of one trip: "refresh before booking" (owner, 2026-12-25).

The airlines' calendars only price each day's cheapest flight. If another flight is now
the cheapest, this one's price can't be seen, so it becomes "check price". The other
flight's price is never shown for it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from flightsearch.domain import (
    AIRLINE_NAMES,
    Airport,
    ExchangeRates,
    Leg,
    PriceConfidence,
    Provider,
    Trip,
)
from flightsearch.providers.base import RefreshableProvider


@dataclass(frozen=True, slots=True)
class FlightRef:
    """Which flight to refresh. Times are local, in each airport's time zone."""

    provider: Provider
    origin: Airport
    destination: Airport
    departure: datetime
    arrival: datetime


@dataclass(frozen=True, slots=True)
class RefreshedTrip:
    """The trip with current prices, and a warning for each one that can't be seen."""

    trip: Trip
    warnings: tuple[str, ...]
    rates: ExchangeRates | None


async def refresh_flight(
    provider: RefreshableProvider, flight: FlightRef, currency: str, now: datetime
) -> tuple[Leg, str | None]:
    """The flight with its current price, or as "check price" with a warning."""
    route, day = (flight.origin, flight.destination), flight.departure.date()
    fares = await provider.get_daily_fares(*route, day, day, currency, refresh=True)
    if (cheapest := _find(flight, fares)) is not None:
        return cheapest, None

    label = (
        f"{AIRLINE_NAMES[flight.provider]} {flight.origin.iata}-{flight.destination.iata} "
        f"on {day.isoformat()}"
    )
    # Not refreshed: this only confirms that the flight exists.
    others = await provider.get_flights_for_day(*route, day)
    listed = _find(flight, others)
    if listed is None and (provider.lists_every_flight or not fares):
        warning = (
            f"{label}: this flight is no longer listed. It may be sold out or have a new time."
        )
    else:
        warning = f"{label}: this flight's price can't be seen. Check it on the airline's site."
    if listed is not None:
        return listed, warning
    # The booking link shows the whole day, so any flight that day has the right one.
    link = next((leg.booking_url for leg in [*fares, *others]), None)
    return _without_price(flight, link, now), warning


def _find(flight: FlightRef, legs: Iterable[Leg]) -> Leg | None:
    return next((leg for leg in legs if leg.departure == flight.departure), None)


def _without_price(flight: FlightRef, booking_url: str | None, now: datetime) -> Leg:
    return Leg(
        provider=flight.provider,
        airline=None,
        flight_number=None,
        origin=flight.origin,
        destination=flight.destination,
        departure=flight.departure,
        arrival=flight.arrival,
        price=None,
        price_confidence=PriceConfidence.CHECK,
        booking_url=booking_url,
        fetched_at=now,
    )
