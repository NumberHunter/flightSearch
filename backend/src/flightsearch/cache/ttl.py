"""How long cached data stays valid (owner, 2026-12-11).

Prices for flights soon change fastest, so their entries expire soonest.
"""

from __future__ import annotations

from datetime import date, timedelta

# (up to this many days until departure, time to live), checked in order.
PRICE_TTL_BANDS: tuple[tuple[int, timedelta], ...] = (
    (3, timedelta(minutes=15)),
    (7, timedelta(minutes=30)),
    (30, timedelta(minutes=90)),
    (90, timedelta(hours=6)),
)
PRICE_TTL_LATER = timedelta(hours=12)  # 91 days or more

ROUTES_TTL = timedelta(hours=24)
RATES_TTL = timedelta(hours=6)  # the ECB publishes once per working day
WIZZAIR_VERSION_TTL = timedelta(days=90)  # replaced long before that


def flight_ttl(day: date, today: date) -> timedelta:
    """Time to live for one day's flights, by days until departure."""
    days_until = (day - today).days
    for max_days, ttl in PRICE_TTL_BANDS:
        if days_until <= max_days:
            return ttl
    return PRICE_TTL_LATER
