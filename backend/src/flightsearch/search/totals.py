"""What a trip costs, including what can't be added up.

Ranking, the command line and the API all use this, so they always agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from flightsearch.domain import BASE_CURRENCY, ExchangeRates, Money, PriceConfidence, Trip


@dataclass(frozen=True, slots=True)
class TripTotal:
    """`euros` plus `unconverted`, plus anything unknown if `check_price` is set.

    `euros` is None when no price is in, or converts to, euros: never read it as zero.
    """

    euros: Money | None
    unconverted: tuple[Money, ...]  # one per currency without an exchange rate, by code
    is_estimate: bool  # part of `euros` was converted; the card's rate will differ
    check_price: bool  # at least one flight's price is unknown or unconfirmed


def trip_total(trip: Trip, rates: ExchangeRates | None) -> TripTotal:
    euros: Decimal | None = None
    unconverted: dict[str, Decimal] = {}
    is_estimate = False
    for leg in trip.legs:
        price = leg.price
        if price is None:
            continue
        if price.currency != BASE_CURRENCY and rates is not None and rates.covers(price.currency):
            price = rates.convert(price, BASE_CURRENCY)
            is_estimate = True
        if price.currency == BASE_CURRENCY:
            euros = (euros or Decimal(0)) + price.amount
        else:
            unconverted[price.currency] = unconverted.get(price.currency, Decimal(0)) + price.amount
    return TripTotal(
        euros=None if euros is None else Money(euros, BASE_CURRENCY),
        unconverted=tuple(Money(unconverted[code], code) for code in sorted(unconverted)),
        is_estimate=is_estimate,
        check_price=trip.price_confidence is PriceConfidence.CHECK,
    )
