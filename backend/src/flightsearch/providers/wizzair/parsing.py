"""Turning Wizz Air's responses into domain objects.

Covers the calendar and timetable (`search/timetableV2`), flight durations from the
smart search (`search/SmartSearchCheapFlightsV2`) and the route map (`asset/map`).
Pure functions with no I/O, tested against the saved responses in
`tests/fixtures/wizzair/`. Their README lists what the real responses look like.

Parsing is defensive in two different ways:
- Expected gaps are skipped: days for airports other than the requested ones (Wizz Air
  swaps in nearby airports), routes in the smart search without a duration.
- Unexpected shapes raise `ProviderResponseError`, so a changed endpoint fails loudly
  instead of silently returning fewer flights.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from flightsearch.domain import Airport, Leg, Money, PriceConfidence, Provider
from flightsearch.providers.base import ProviderResponseError

BOOKING_URL = "https://www.wizzair.com/en-gb/booking/select-flight/{origin}/{destination}/{day}/null/1/0/0/null"

PRICED = "price"
CHECK_PRICE = "checkPrice"  # comes with an amount of 0.0, which means unknown, not free


def booking_url(origin: Airport, destination: Airport, day: date) -> str:
    """Deep link to Wizz Air's flight selection page for one adult, one way."""
    return BOOKING_URL.format(origin=origin.iata, destination=destination.iata, day=day.isoformat())


def _error(message: str) -> ProviderResponseError:
    return ProviderResponseError(Provider.WIZZAIR, message)


# --- Timetable -------------------------------------------------------------------------


def validation_codes(payload: object) -> list[str]:
    """The `validationCodes` of an HTTP 400 response, e.g. ["InvalidMarket"]."""
    if isinstance(payload, dict) and isinstance(codes := payload.get("validationCodes"), list):
        return [str(code) for code in codes]
    return []


def timetable_has_flights(payload: object, *, origin: Airport, destination: Airport) -> bool:
    """Whether the response has any day for exactly this route."""
    return bool(_route_days(payload, origin, destination))


def parse_timetable(
    payload: object,
    *,
    origin: Airport,
    destination: Airport,
    duration: timedelta,
    fetched_at: datetime,
    every_flight: bool = False,
) -> list[Leg]:
    """Parse a `timetableV2` response sent with one route.

    By default: one leg per day, the cheapest flight, with its price. With
    `every_flight`, every departure that day: the cheapest keeps the price and the
    others are CHECK legs without one.

    The response has no arrival times, so each arrival is the departure plus
    `duration`, worked out in UTC so time zones and daylight saving are respected.
    Days for other airports (Wizz Air expands city codes and swaps in airports it
    serves) are skipped.
    """
    if duration <= timedelta(0):
        raise ValueError(f"duration must be positive, got {duration}")
    legs: list[Leg] = []
    for day in _route_days(payload, origin, destination):
        cheapest = _local_datetime(day.get("departureDate"), origin, "departureDate")
        price = _parse_price(day, cheapest)
        departures = _departures(day, origin, cheapest) if every_flight else [cheapest]
        for departure in departures:
            is_cheapest = departure == cheapest
            leg_price = price if is_cheapest else None
            legs.append(
                _leg(
                    origin=origin,
                    destination=destination,
                    departure=departure,
                    duration=duration,
                    price=leg_price,
                    fetched_at=fetched_at,
                )
            )
    return legs


def _route_days(payload: object, origin: Airport, destination: Airport) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise _error(f"Expected a JSON object, got {type(payload).__name__}")
    days = payload.get("outboundFlights")
    if days is None:
        return []
    if not isinstance(days, list):
        raise _error("'outboundFlights' should be a list")
    matching: list[dict[str, Any]] = []
    for day in days:
        if not isinstance(day, dict):
            raise _error(f"Expected each day to be an object, got {type(day).__name__}")
        route = (day.get("departureStation"), day.get("arrivalStation"))
        if route == (origin.iata, destination.iata):
            matching.append(day)
    return matching


def _parse_price(day: dict[str, Any], departure: datetime) -> Money | None:
    """The cheapest flight's price, or None when Wizz Air doesn't give one."""
    flight = f"Flight at {departure.isoformat()}"
    price_type = day.get("priceType")
    if price_type == CHECK_PRICE:
        return None
    if price_type != PRICED:
        raise _error(f"{flight}: unknown priceType {price_type!r}")
    price = day.get("price")
    if not isinstance(price, dict):
        raise _error(f"{flight}: 'price' should be an object, got {price!r}")
    amount, currency = price.get("amount"), price.get("currencyCode")
    if isinstance(amount, bool) or not isinstance(amount, int | float | str):
        raise _error(f"{flight}: price amount should be a number: {price!r}")
    if not isinstance(currency, str):
        raise _error(f"{flight}: price has no currency code: {price!r}")
    try:
        # str() first: Decimal(22.99) would carry the float's binary rounding error.
        value = Decimal(str(amount))
        if value <= 0:
            return None  # a zero price is never a real fare: treat it as unknown
        return Money(value, currency)
    except (ArithmeticError, ValueError) as exc:
        raise _error(f"{flight}: invalid price {price!r}: {exc}") from exc


def _departures(day: dict[str, Any], origin: Airport, cheapest: datetime) -> list[datetime]:
    """Every departure that day, in time order. Falls back to the cheapest alone."""
    listed = day.get("departureDates")
    if listed is None:
        return [cheapest]
    if not isinstance(listed, list):
        raise _error(f"Flight at {cheapest.isoformat()}: 'departureDates' should be a list")
    departures = {cheapest}
    for item in listed:
        if not isinstance(item, dict):
            raise _error(
                f"Flight at {cheapest.isoformat()}: each departureDates entry should be an object"
            )
        departures.add(_local_datetime(item.get("date"), origin, "departureDates.date"))
    return sorted(departures)


def _local_datetime(value: object, airport: Airport, field: str) -> datetime:
    """Wizz Air sends airport-local times with no offset; attach the airport's zone."""
    if not isinstance(value, str):
        raise _error(f"'{field}' should be a string, got {value!r}")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise _error(f"'{field}' is not a date-time: {value!r}") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=airport.timezone)
    return parsed.astimezone(airport.timezone)


def _leg(
    *,
    origin: Airport,
    destination: Airport,
    departure: datetime,
    duration: timedelta,
    price: Money | None,
    fetched_at: datetime,
) -> Leg:
    arrival = (departure.astimezone(UTC) + duration).astimezone(destination.timezone)
    try:
        return Leg(
            provider=Provider.WIZZAIR,
            airline=None,  # Wizz Air flies as W6, W4 and W9, and the response doesn't say which
            flight_number=None,  # not in the response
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


# --- Flight durations ------------------------------------------------------------------


def parse_flight_durations(payload: object, *, origin: Airport) -> dict[str, timedelta]:
    """Flight duration to each destination from a smart search for one origin.

    Keys are destination IATA codes. Routes without a duration are left out.
    """
    if not isinstance(payload, dict) or not isinstance(items := payload.get("items"), list):
        raise _error("Smart search response has no 'items' list")
    durations: dict[str, timedelta] = {}
    for item in items:
        if not isinstance(item, dict):
            raise _error(f"Expected each smart search item to be an object: {item!r}")
        flight = item.get("outboundFlight")
        if not isinstance(flight, dict):
            raise _error("Smart search item has no 'outboundFlight' object")
        if flight.get("departureStation") != origin.iata:
            continue
        destination, minutes = flight.get("arrivalStation"), flight.get("flightDurationMinutes")
        if minutes is None:
            continue
        if not isinstance(destination, str):
            raise _error(f"Smart search item has no arrival station: {flight!r}")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
            raise _error(f"{origin.iata}-{destination}: invalid flightDurationMinutes {minutes!r}")
        durations[destination] = timedelta(minutes=minutes)
    return durations


# --- Route map -------------------------------------------------------------------------


def parse_routes(payload: object, *, origin: Airport) -> list[str]:
    """IATA codes of the airports Wizz Air flies to directly from `origin`, sorted.

    City groups (`isFakeStation`, e.g. LON, MIL) are left out. An airport Wizz Air
    doesn't serve isn't in the map at all, which gives an empty list.
    """
    cities, fake = _map_cities(payload)
    found = next((city for city in cities if city["iata"] == origin.iata), None)
    if found is None:
        return []
    return _city_routes(found, fake)


def parse_route_network(payload: object) -> dict[str, list[str]]:
    """Every airport's direct destinations from the route map, keyed by IATA code.

    City groups are left out, as origins and as destinations.
    """
    cities, fake = _map_cities(payload)
    return {city["iata"]: _city_routes(city, fake) for city in cities if city["iata"] not in fake}


def _map_cities(payload: object) -> tuple[list[dict[str, Any]], set[str]]:
    if not isinstance(payload, dict) or not isinstance(cities := payload.get("cities"), list):
        raise _error("Route map has no 'cities' list")
    fake: set[str] = set()
    for city in cities:
        if not isinstance(city, dict) or not isinstance(city.get("iata"), str):
            raise _error(f"Route map entry has no IATA code: {city!r}")
        if city.get("isFakeStation"):
            fake.add(city["iata"])
    return cities, fake


def _city_routes(city: dict[str, Any], fake: set[str]) -> list[str]:
    code = city["iata"]
    connections = city.get("connections")
    if not isinstance(connections, list):
        raise _error(f"{code} has no 'connections' list in the route map")
    routes: set[str] = set()
    for connection in connections:
        if not isinstance(connection, dict) or not isinstance(connection.get("iata"), str):
            raise _error(f"{code}: route map connection has no IATA code: {connection!r}")
        if connection["iata"] in fake or connection.get("isDirectFlight") is False:
            continue
        routes.add(connection["iata"])
    return sorted(routes)
