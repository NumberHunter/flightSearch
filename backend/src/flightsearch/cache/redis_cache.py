"""RedisCache: the `Cache` interface on Redis, the only store (owner, 2026-12-11).

Run it locally with `docker compose up -d` in `infra/`. Tests use `fakeredis`
instead of a server.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta

from redis.asyncio import BlockingConnectionPool, Redis
from redis.exceptions import RedisError

from flightsearch.cache.base import CacheUnavailableError

# Docker Compose maps Redis to 6380, so it can't collide with a Redis on 6379 (e.g. in WSL).
DEFAULT_REDIS_URL = "redis://localhost:6380/0"
# Short timeouts: when Redis isn't running, search should notice quickly and carry on.
DEFAULT_TIMEOUT_SECONDS = 0.5
# A search with stops makes hundreds of lookups at once. They take turns on a few
# connections; the client's default pool refuses the 101st instead.
MAX_CONNECTIONS = 20
MAX_WAIT_SECONDS = 30


class RedisCache:
    """Pass in a `redis.asyncio.Redis` client (or a fakeredis one), or use `from_url`."""

    def __init__(self, client: Redis) -> None:
        self._client = client

    @classmethod
    def from_url(
        cls, url: str = DEFAULT_REDIS_URL, *, timeout: float = DEFAULT_TIMEOUT_SECONDS
    ) -> RedisCache:
        pool = BlockingConnectionPool.from_url(
            url,
            max_connections=MAX_CONNECTIONS,
            timeout=MAX_WAIT_SECONDS,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
        )
        return cls(Redis.from_pool(pool))

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        if not keys:
            return []
        try:
            values = await self._client.mget(keys)
        except (RedisError, OSError) as exc:
            raise CacheUnavailableError(f"Redis: {type(exc).__name__}: {exc}") from exc
        return [_as_bytes(value) for value in values]

    async def set_many(self, entries: Mapping[str, tuple[bytes, timedelta]]) -> None:
        if not entries:
            return
        try:
            async with self._client.pipeline(transaction=False) as pipe:
                for key, (value, ttl) in entries.items():
                    pipe.set(key, value, px=max(1, int(ttl.total_seconds() * 1000)))
                await pipe.execute()
        except (RedisError, OSError) as exc:
            raise CacheUnavailableError(f"Redis: {type(exc).__name__}: {exc}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()


def _as_bytes(value: object) -> bytes | None:
    if value is None or isinstance(value, bytes):
        return value
    if isinstance(value, str):  # a client created with decode_responses=True
        return value.encode()
    raise CacheUnavailableError(f"Redis returned an unexpected value type: {type(value).__name__}")
