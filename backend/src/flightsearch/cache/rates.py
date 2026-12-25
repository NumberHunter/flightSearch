"""The ECB's exchange rates through the cache, for 6 hours (owner, 2026-12-11)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from flightsearch.cache.base import Cache, CacheUnavailableError
from flightsearch.cache.keys import RATES_KEY
from flightsearch.cache.serialization import CacheDataError, dump_rates, load_rates
from flightsearch.cache.ttl import RATES_TTL
from flightsearch.domain import ExchangeRates
from flightsearch.reference import fetch_ecb_rates

logger = logging.getLogger(__name__)


async def cached_exchange_rates(
    cache: Cache, fetch: Callable[[], Awaitable[ExchangeRates]] = fetch_ecb_rates
) -> ExchangeRates:
    """Today's rates from the cache, or fetched and cached. Works without the cache."""
    try:
        raw = (await cache.get_many([RATES_KEY]))[0]
    except CacheUnavailableError as exc:
        logger.warning("Cache unavailable (%s); fetching exchange rates without it", exc)
        return await fetch()
    if raw is not None:
        try:
            return load_rates(raw)
        except CacheDataError as exc:
            logger.warning("Ignoring unreadable cache entry %s: %s", RATES_KEY, exc)
    rates = await fetch()
    try:
        await cache.set_many({RATES_KEY: (dump_rates(rates), RATES_TTL)})
    except CacheUnavailableError as exc:
        logger.warning("Cache unavailable (%s); exchange rates not cached", exc)
    return rates
