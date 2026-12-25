"""Showing a search result as plain text.

Prices use currency codes and arrows are "->", so the output works in any terminal and
when it's saved to a file.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

from flightsearch.domain import AIRLINE_NAMES, ExchangeRates, Leg, PriceConfidence, Trip
from flightsearch.search import SearchResult, trip_total


def format_result(result: SearchResult, *, now: datetime, links: bool = True) -> str:
    lines: list[str] = []
    for number, trip in enumerate(result.trips, start=1):
        lines += _trip_lines(number, trip, result.rates, now, links)
        lines.append("")
    if not result.trips:
        lines += [_nothing_found(result), ""]
    lines.append(_checked(result))
    if any(trip_total(trip, result.rates).is_estimate for trip in result.trips):
        lines.append("\"About\" totals use today's exchange rates; your card's rate will differ.")
    if result.trips:
        lines.append("Prices are base fares for one adult. Bags and seats cost extra.")
    return "\n".join(lines)


def _trip_lines(
    number: int, trip: Trip, rates: ExchangeRates | None, now: datetime, links: bool
) -> Iterator[str]:
    parts = [format_total(trip, rates)]
    if trip.nights is not None:
        parts.append(f"{trip.nights} night{'' if trip.nights == 1 else 's'}")
    oldest = min(leg.fetched_at for leg in trip.legs)
    parts.append(f"checked {format_age(now - oldest)}")
    yield f"{number}. {', '.join(parts)}"
    for label, journey in zip(("Out ", "Back"), trip.journeys, strict=False):
        for leg in journey.legs:
            yield f"   {label}  {_format_leg(leg)}"
            if links and leg.booking_url is not None:
                yield f"         {leg.booking_url}"


def _format_leg(leg: Leg) -> str:
    days_later = (leg.arrival.date() - leg.departure.date()).days
    arrival = f"{leg.arrival:%H:%M}" + (f" (+{days_later} day)" if days_later else "")
    airline = AIRLINE_NAMES[leg.provider]
    if leg.flight_number is not None:
        airline += f" {leg.flight_number}"
    price = "check price" if leg.price is None else str(leg.price)
    if leg.price is not None and leg.price_confidence is PriceConfidence.CHECK:
        price += " (check price)"
    return (
        f"{leg.departure:%a %d %b %Y  %H:%M} {leg.origin.iata} -> "
        f"{arrival} {leg.destination.iata}  {airline}  {price}"
    )


def format_total(trip: Trip, rates: ExchangeRates | None) -> str:
    """The total in euros, plus anything that can't be converted or isn't known."""
    total = trip_total(trip, rates)
    amounts = [str(money) for money in (total.euros, *total.unconverted) if money is not None]
    if total.check_price:
        amounts.append("check price")
    return ("about " if total.is_estimate else "") + " + ".join(amounts)


def format_age(age: timedelta) -> str:
    minutes = int(age.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    return f"{minutes // 60} h ago"


def _nothing_found(result: SearchResult) -> str:
    if result.routes:
        return "No trips found: there are direct flights, but none that fit these dates."
    if any(report.failed for report in result.airlines):
        return "No trips found: none of the airlines that could be checked flies direct."
    return "No trips found: none of the airlines flies direct between these places."


def _checked(result: SearchResult) -> str:
    airlines = []
    for report in result.airlines:
        count = len(report.routes)
        status = "failed" if report.failed else f"{count} route{'' if count == 1 else 's'}"
        airlines.append(f"{AIRLINE_NAMES[report.provider]} ({status})")
    return f"Checked {', '.join(airlines)} in {result.seconds:.1f} s."
