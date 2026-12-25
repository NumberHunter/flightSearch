import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fakeredis import FakeAsyncRedis

from flightsearch.cache import CacheUnavailableError, RedisCache, cached_exchange_rates
from flightsearch.cache.keys import RATES_KEY
from flightsearch.domain import ExchangeRates

RATES = ExchangeRates(date(2026, 12, 11), {"GBP": Decimal("0.83413")})


class Fetcher:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> ExchangeRates:
        self.calls += 1
        return RATES


class DownCache:
    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        raise CacheUnavailableError("connection refused")

    async def set_many(self, entries: Mapping[str, tuple[bytes, timedelta]]) -> None:
        raise CacheUnavailableError("connection refused")

    async def aclose(self) -> None:
        pass


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis()
    yield client
    await client.aclose()


async def test_rates_are_fetched_once_and_cached_for_6_hours(redis: FakeAsyncRedis) -> None:
    fetch = Fetcher()
    cache = RedisCache(redis)

    assert await cached_exchange_rates(cache, fetch) == RATES
    assert await cached_exchange_rates(cache, fetch) == RATES
    assert fetch.calls == 1
    assert 5 * 3600 * 1000 < await redis.pttl(RATES_KEY) <= 6 * 3600 * 1000


async def test_an_unreadable_entry_is_fetched_again(redis: FakeAsyncRedis) -> None:
    fetch = Fetcher()
    await redis.set(RATES_KEY, b"garbage")

    assert await cached_exchange_rates(RedisCache(redis), fetch) == RATES
    assert fetch.calls == 1


async def test_works_without_the_cache(caplog: pytest.LogCaptureFixture) -> None:
    fetch = Fetcher()

    with caplog.at_level(logging.WARNING):
        assert await cached_exchange_rates(DownCache(), fetch) == RATES

    assert fetch.calls == 1
    assert "Cache unavailable" in caplog.text
