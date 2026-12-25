"""Turning easyJet's responses into domain objects.

Covers the fare calendar (`GetLowestDailyFares`) and the route list embedded in the
homepage (`__NEXT_DATA__` → `validRoutes`). Pure functions with no I/O, tested
against the saved responses in `tests/fixtures/easyjet/`. Their README lists what
the real responses look like.

Parsing is defensive in two different ways:
- Expected gaps are skipped: days for airports other than the requested ones,
  connections easyJet sells (`isWorldwide`), easyJet's city groups (`*LO`).
- Unexpected shapes raise `ProviderResponseError`, so a changed endpoint fails loudly
  instead of silently returning fewer flights.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from flightsearch.domain import Airport, Leg, Money, PriceConfidence, Provider
from flightsearch.providers.base import ProviderResponseError

AIRLINE = "U2"  # easyJet's IATA code; easyJet Europe and Switzerland also sell under it
BOOKING_URL = (
    "https://www.easyjet.com/deeplink?lang=EN&dep={origin}&dest={destination}"
    "&dd={day}&apax=1&cpax=0&ipax=0&isOneWay=on"
)
CITY_GROUP_PREFIX = "*"  # easyJet's own airport groups, e.g. *LO London

_NEXT_DATA = re.compile(r'<script[^>]*\bid="__NEXT_DATA__"[^>]*>(?P<json>.*?)</script>', re.DOTALL)


def booking_url(origin: Airport, destination: Airport, day: date) -> str:
    """Deep link to easyJet's flight selection page for one adult, one way."""
    return BOOKING_URL.format(origin=origin.iata, destination=destination.iata, day=day.isoformat())


def _error(message: str) -> ProviderResponseError:
    return ProviderResponseError(Provider.EASYJET, message)


# --- Fare calendar ---------------------------------------------------------------------


def parse_lowest_daily_fares(
    payload: object,
    *,
    origin: Airport,
    destination: Airport,
    currency: str,
    fetched_at: datetime,
) -> list[Leg]:
    """Parse a `GetLowestDailyFares` response: the cheapest flight of each day.

    The response doesn't repeat the currency, so `currency` is the one requested.
    The price is `outboundPrice`, the one-way price; `returnPrice` (apparently the
    price as the return leg of a round trip booked together) is ignored. A missing
    or zero price makes the leg a CHECK leg, never a free one.
    """
    if not isinstance(payload, list):
        raise _error(f"Expected a JSON list, got {type(payload).__name__}")
    legs: list[Leg] = []
    for entry in payload:
        if not isinstance(entry, dict):
            raise _error(f"Expected each day to be an object, got {type(entry).__name__}")
        if entry.get("serviceError") is not None:
            raise _error(f"Fare calendar reported an error: {entry['serviceError']!r}")
        route = (entry.get("departureAirport"), entry.get("arrivalAirport"))
        if route != (origin.iata, destination.iata):
            continue
        legs.append(_leg(entry, origin, destination, currency, fetched_at))
    return legs


def _leg(
    entry: dict[str, Any],
    origin: Airport,
    destination: Airport,
    currency: str,
    fetched_at: datetime,
) -> Leg:
    departure = _local_datetime(entry.get("departureDateTime"), origin, "departureDateTime")
    arrival = _local_datetime(entry.get("arrivalDateTime"), destination, "arrivalDateTime")
    price = _parse_price(entry.get("outboundPrice"), currency, departure)
    try:
        return Leg(
            provider=Provider.EASYJET,
            airline=AIRLINE,
            flight_number=_flight_number(entry.get("flightNumber"), departure),
            origin=origin,
            destination=destination,
            departure=departure,
            arrival=arrival,
            price=price,
            price_confidence=PriceConfidence.CHECK if price is None else PriceConfidence.EXACT,
            booking_url=booking_url(origin, destination, departure.date()),
            fetched_at=fetched_at,
        )
    except ValueError as exc:
        raise _error(f"Flight at {departure.isoformat()}: {exc}") from exc


def _flight_number(value: object, departure: datetime) -> str:
    """easyJet sends digits only ("8592"); the leg gets "U28592", like Ryanair's "FR1234"."""
    if not isinstance(value, str) or not value.isdigit():
        raise _error(f"Flight at {departure.isoformat()}: invalid flightNumber {value!r}")
    return f"{AIRLINE}{value}"


def _parse_price(value: object, currency: str, departure: datetime) -> Money | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _error(f"Flight at {departure.isoformat()}: price should be a number: {value!r}")
    # str() first: Decimal(47.49) would carry the float's binary rounding error.
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise _error(f"Flight at {departure.isoformat()}: invalid price {value!r}")
    if amount <= 0:
        return None  # a zero price is never a real fare: treat it as unknown
    return Money(amount, currency)


def _local_datetime(value: object, airport: Airport, field: str) -> datetime:
    """easyJet sends airport-local times with no offset; attach the airport's zone."""
    if not isinstance(value, str):
        raise _error(f"'{field}' should be a string, got {value!r}")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise _error(f"'{field}' is not a date-time: {value!r}") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=airport.timezone)
    return parsed.astimezone(airport.timezone)


# --- Route list ------------------------------------------------------------------------


def extract_valid_routes(html: str) -> object:
    """`props.pageProps.validRoutes` from the homepage's `__NEXT_DATA__` script."""
    match = _NEXT_DATA.search(html)
    if match is None:
        raise _error("Homepage has no __NEXT_DATA__ script")
    try:
        data = json.loads(match.group("json"))
    except ValueError as exc:
        raise _error(f"Homepage __NEXT_DATA__ isn't valid JSON: {exc}") from exc
    try:
        return data["props"]["pageProps"]["validRoutes"]
    except (KeyError, TypeError) as exc:
        raise _error("Homepage __NEXT_DATA__ has no props.pageProps.validRoutes") from exc


def parse_routes(valid_routes: object, *, origin: Airport, today: date) -> list[str]:
    """IATA codes of the airports easyJet flies to directly from `origin`, sorted.

    Left out: connections easyJet sells (`isWorldwide`), easyJet's city groups
    (`*LO`), and routes whose `endDate` is before `today`. Seasonal routes that
    haven't started yet are kept (owner, 2026-12-10).
    """
    entries = _valid_routes(valid_routes).get(origin.iata)
    if entries is None:
        return []
    return _origin_routes(origin.iata, entries, today)


def parse_route_network(valid_routes: object, *, today: date) -> dict[str, list[str]]:
    """Every airport's direct destinations, keyed by IATA code, filtered as `parse_routes`.

    easyJet's city groups (`*LO`) are left out as origins too.
    """
    return {
        code: _origin_routes(code, entries, today)
        for code, entries in _valid_routes(valid_routes).items()
        if not code.startswith(CITY_GROUP_PREFIX)
    }


def _valid_routes(valid_routes: object) -> dict[str, Any]:
    if not isinstance(valid_routes, dict):
        raise _error(f"validRoutes should be an object, got {type(valid_routes).__name__}")
    return valid_routes


def _origin_routes(origin: str, entries: object, today: date) -> list[str]:
    if not isinstance(entries, list):
        raise _error(f"validRoutes[{origin}] should be a list")
    routes: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(code := entry.get("airportCode"), str):
            raise _error(f"{origin}: route entry has no airportCode: {entry!r}")
        if entry.get("isWorldwide") or code.startswith(CITY_GROUP_PREFIX):
            continue
        end = entry.get("endDate")
        if end is not None and _route_date(end, origin, code) < today:
            continue
        routes.add(code)
    return sorted(routes)


def _route_date(value: object, origin: str, code: str) -> date:
    if not isinstance(value, str):
        raise _error(f"{origin}-{code}: endDate should be a string, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise _error(f"{origin}-{code}: endDate is not a date: {value!r}") from exc
