import asyncio
import threading
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fakeredis import FakeAsyncRedis, TcpFakeServer

from flightsearch.cache import CacheUnavailableError, RedisCache


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis()
    yield client
    await client.aclose()


async def test_stores_and_reads_values(redis: FakeAsyncRedis) -> None:
    cache = RedisCache(redis)

    await cache.set_many({"a": (b"1", timedelta(minutes=5)), "b": (b"", timedelta(minutes=5))})

    assert await cache.get_many(["a", "missing", "b"]) == [b"1", None, b""]


async def test_each_key_gets_its_own_time_to_live(redis: FakeAsyncRedis) -> None:
    cache = RedisCache(redis)

    await cache.set_many(
        {"soon": (b"x", timedelta(minutes=15)), "later": (b"y", timedelta(hours=12))}
    )

    assert 0 < await redis.pttl("soon") <= 15 * 60 * 1000
    assert 15 * 60 * 1000 < await redis.pttl("later") <= 12 * 3600 * 1000


async def test_nothing_to_do_sends_nothing(redis: FakeAsyncRedis) -> None:
    cache = RedisCache(redis)

    assert await cache.get_many([]) == []
    await cache.set_many({})


async def test_decoded_responses_come_back_as_bytes() -> None:
    client = FakeAsyncRedis(decode_responses=True)
    cache = RedisCache(client)

    await cache.set_many({"a": (b"1", timedelta(minutes=5))})

    assert await cache.get_many(["a"]) == [b"1"]
    await client.aclose()


async def test_an_unreachable_server_is_unavailable() -> None:
    cache = RedisCache.from_url("redis://127.0.0.1:1/0", timeout=0.2)

    with pytest.raises(CacheUnavailableError):
        await cache.get_many(["a"])
    with pytest.raises(CacheUnavailableError):
        await cache.set_many({"a": (b"1", timedelta(minutes=1))})
    await cache.aclose()


async def test_many_lookups_at_once_take_turns() -> None:
    """A search with stops makes hundreds, and the client's default pool refuses the 101st."""
    server = TcpFakeServer(("127.0.0.1", 0), server_type="redis")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cache = RedisCache.from_url(f"redis://127.0.0.1:{server.server_address[1]}/0", timeout=10)
    try:
        values = await asyncio.gather(*(cache.get_many([f"key{n}"]) for n in range(300)))
        assert values == [[None]] * 300
    finally:
        await cache.aclose()
        server.shutdown()
        server.server_close()
