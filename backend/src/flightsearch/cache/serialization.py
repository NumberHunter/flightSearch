"""Our own JSON format for cached values (owner, 2026-12-11).

Never pickle: it's unsafe to load and breaks when classes change. Legs store airports
as IATA codes and are rebuilt through the airport repository, so a leg read back is
validated by `Leg` like any other. Prices are decimal strings, so they stay exact.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from flightsearch.domain import ExchangeRates, Leg, Money, PriceConfidence, Provider
from flightsearch.reference import AirportRepository


class CacheDataError(ValueError):
    """A cached value couldn't be read. The caller treats it as a miss."""


def _dumps(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def _loads(data: bytes) -> Any:
    try:
        return json.loads(data)
    except ValueError as exc:
        raise CacheDataError(f"Not valid JSON: {exc}") from exc


# --- Legs ------------------------------------------------------------------------------


def dump_legs(legs: list[Leg]) -> bytes:
    return _dumps([_leg_to_dict(leg) for leg in legs])


def load_legs(data: bytes, airports: AirportRepository) -> list[Leg]:
    items = _loads(data)
    if not isinstance(items, list):
        raise CacheDataError("Expected a list of legs")
    return [_leg_from_dict(item, airports) for item in items]


def _leg_to_dict(leg: Leg) -> dict[str, Any]:
    return {
        "provider": leg.provider.value,
        "airline": leg.airline,
        "flight_number": leg.flight_number,
        "origin": leg.origin.iata,
        "destination": leg.destination.iata,
        "departure": leg.departure.isoformat(),
        "arrival": leg.arrival.isoformat(),
        "price": None
        if leg.price is None
        else {"amount": str(leg.price.amount), "currency": leg.price.currency},
        "price_confidence": leg.price_confidence.value,
        "booking_url": leg.booking_url,
        "fetched_at": leg.fetched_at.isoformat(),
    }


def _leg_from_dict(item: object, airports: AirportRepository) -> Leg:
    if not isinstance(item, dict):
        raise CacheDataError(f"Expected a leg object, got {item!r}")
    try:
        origin = airports.get(item["origin"])
        destination = airports.get(item["destination"])
        price = item["price"]
        return Leg(
            provider=Provider(item["provider"]),
            airline=item["airline"],
            flight_number=item["flight_number"],
            origin=origin,
            destination=destination,
            departure=datetime.fromisoformat(item["departure"]).astimezone(origin.timezone),
            arrival=datetime.fromisoformat(item["arrival"]).astimezone(destination.timezone),
            price=None if price is None else Money(Decimal(price["amount"]), price["currency"]),
            price_confidence=PriceConfidence(item["price_confidence"]),
            booking_url=item["booking_url"],
            fetched_at=datetime.fromisoformat(item["fetched_at"]),
        )
    # KeyError also covers an airport no longer in the repository (UnknownAirportError).
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise CacheDataError(f"Invalid cached leg {item!r}: {exc}") from exc


# --- Routes ----------------------------------------------------------------------------


def dump_routes(routes: list[str]) -> bytes:
    return _dumps(routes)


def load_routes(data: bytes) -> list[str]:
    routes = _loads(data)
    if not isinstance(routes, list) or not all(isinstance(code, str) for code in routes):
        raise CacheDataError("Expected a list of airport codes")
    return routes


def dump_network(network: dict[str, list[str]]) -> bytes:
    return _dumps(network)


def load_network(data: bytes) -> dict[str, list[str]]:
    network = _loads(data)
    if not isinstance(network, dict):
        raise CacheDataError("Expected a route network object")
    return {origin: load_routes(_dumps(routes)) for origin, routes in network.items()}


# --- Exchange rates --------------------------------------------------------------------


def dump_rates(rates: ExchangeRates) -> bytes:
    return _dumps(
        {
            "as_of": rates.as_of.isoformat(),
            "per_euro": {currency: str(rate) for currency, rate in rates.per_euro.items()},
        }
    )


def load_rates(data: bytes) -> ExchangeRates:
    item = _loads(data)
    try:
        return ExchangeRates(
            as_of=date.fromisoformat(item["as_of"]),
            per_euro={currency: Decimal(rate) for currency, rate in item["per_euro"].items()},
        )
    except (KeyError, TypeError, AttributeError, ValueError, InvalidOperation) as exc:
        raise CacheDataError(f"Invalid cached exchange rates: {exc}") from exc
