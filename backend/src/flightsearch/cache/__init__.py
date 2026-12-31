"""The price cache: Redis, behind a small interface, wrapped around the providers."""

from flightsearch.cache.base import Cache, CacheUnavailableError
from flightsearch.cache.provider import CachedProvider
from flightsearch.cache.rates import cached_exchange_rates
from flightsearch.cache.redis_cache import DEFAULT_REDIS_URL, RedisCache
from flightsearch.cache.wizzair_version import SavedWizzAirVersion

__all__ = [
    "DEFAULT_REDIS_URL",
    "Cache",
    "CacheUnavailableError",
    "CachedProvider",
    "RedisCache",
    "SavedWizzAirVersion",
    "cached_exchange_rates",
]
