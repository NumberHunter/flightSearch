"""Finding Wizz Air's new API version when the old one stops working."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakeredis import FakeAsyncRedis

from flightsearch.cache import CacheUnavailableError, RedisCache, SavedWizzAirVersion
from flightsearch.cache.keys import WIZZAIR_VERSION_KEY
from flightsearch.providers import (
    ProviderResponseError,
    ProviderThrottledError,
    ProviderUnavailableError,
    RateLimiter,
)
from flightsearch.providers.wizzair import WizzAirProvider
from flightsearch.providers.wizzair.version import likely_next
from flightsearch.reference import InMemoryAirportRepository

AIRPORTS = InMemoryAirportRepository.load_default()
VAR, MAD = AIRPORTS.get("VAR"), AIRPORTS.get("MAD")
FIXTURE = Path(__file__).parent / "fixtures/wizzair/timetable_SOF_LTN_2026-12-07_2027-01-17.json"
FLIGHTS = json.loads(FIXTURE.read_text(encoding="utf-8"))
OLD = "29.33.0"


class Site:
    """Wizz Air's API: `version` works and any other gets HTTP 404."""

    def __init__(self, version: str, answer: Any = FLIGHTS) -> None:
        self.version = version
        self.answer = answer
        self.asked: list[str] = []  # the version in each request
        self.refuse_with: int | None = None  # for versions other than OLD

    def __call__(self, request: httpx.Request) -> httpx.Response:
        version = request.url.path.split("/")[1]
        self.asked.append(version)
        if self.refuse_with is not None and version != OLD:
            return httpx.Response(self.refuse_with)
        if version != self.version:
            return httpx.Response(404, text="<html>Not found</html>")
        return httpx.Response(200, json=self.answer)


class Store:
    def __init__(self, version: str | None = None) -> None:
        self.version = version

    async def load(self) -> str | None:
        return self.version

    async def save(self, version: str) -> None:
        self.version = version


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def wizz(site: Site, clock: Callable[[], datetime] | None = None, **more: Any) -> WizzAirProvider:
    return WizzAirProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(site)),
        rate_limiter=RateLimiter(0),
        backoff_seconds=0,
        guess_interval=0,
        clock=clock or Clock(),
        **{"api_version": OLD, **more},
    )


async def look_up(provider: WizzAirProvider) -> None:
    """A lookup with no flights for its own route, so it's a single request."""
    assert await provider.get_daily_fares(VAR, MAD, date(2027, 2, 1), date(2027, 2, 2)) == []


@pytest.mark.parametrize(
    ("old", "new"), [("29.29.0", "29.31.0"), ("29.31.0", "29.31.1"), ("29.31.1", "29.33.0")]
)
def test_would_have_found_every_change_seen_so_far(old: str, new: str) -> None:
    assert new in likely_next(old)


async def test_carries_on_with_the_new_version_and_saves_it() -> None:
    site, store = Site("29.35.0"), Store()
    provider = wizz(site, version_store=store)

    await look_up(provider)
    await look_up(provider)

    assert store.version == "29.35.0"
    # Failed, two guesses, then this lookup and the next with the version found.
    assert site.asked == [OLD, "29.34.0", "29.35.0", "29.35.0", "29.35.0"]


async def test_many_lookups_at_once_look_for_it_once() -> None:
    site = Site("29.34.0")
    provider = wizz(site)

    await asyncio.gather(*(look_up(provider) for _ in range(20)))

    assert site.asked.count(OLD) == 1
    assert site.asked.count("29.34.0") == 21  # the guess, then each lookup


async def test_a_change_during_a_search_is_found_once() -> None:
    site = Site(OLD)
    provider = wizz(site)
    await look_up(provider)

    site.version, site.asked = "29.34.0", []
    await asyncio.gather(*(look_up(provider) for _ in range(5)))

    assert site.asked.count("29.34.0") == 6


async def test_starts_from_the_saved_version_unless_the_setting_is_newer() -> None:
    saved = Site("29.40.0")
    await look_up(wizz(saved, version_store=Store("29.40.0")))
    assert saved.asked == ["29.40.0"]

    newer_setting = Site("30.1.0")
    await look_up(wizz(newer_setting, version_store=Store("29.40.0"), api_version="30.1.0"))
    assert newer_setting.asked == ["30.1.0"]


async def test_uses_a_version_another_process_found() -> None:
    site, store = Site(OLD), Store()
    provider = wizz(site, version_store=store)
    await look_up(provider)

    site.version = store.version = "31.7.2"  # too far ahead to guess
    await look_up(provider)

    assert site.asked[-1] == "31.7.2"


async def test_waits_30_minutes_after_finding_nothing() -> None:
    site, clock = Site("35.0.0"), Clock()
    provider = wizz(site, clock)
    with pytest.raises(ProviderResponseError, match="WIZZAIR_API_VERSION"):
        await look_up(provider)
    assert len(site.asked) == 1 + len(likely_next(OLD))

    site.asked = []
    clock.now += timedelta(minutes=29)
    with pytest.raises(ProviderResponseError):
        await look_up(provider)
    assert site.asked == []

    site.version = "29.34.0"
    clock.now += timedelta(minutes=2)
    await look_up(provider)


@pytest.mark.parametrize(
    ("status", "error"),
    [(403, ProviderThrottledError), (429, ProviderThrottledError), (503, ProviderUnavailableError)],
)
async def test_stops_guessing_when_refused(status: int, error: type[Exception]) -> None:
    site = Site("29.35.0")
    site.refuse_with = status
    provider = wizz(site, max_attempts=1)

    with pytest.raises(error):
        await look_up(provider)

    assert site.asked == [OLD, "29.34.0"]


@pytest.mark.parametrize(
    "answer", [{"outboundFlights": "changed"}, {"flights": []}, {"outboundFlights": []}]
)
async def test_a_version_it_cant_read_is_not_used(answer: Any) -> None:
    store = Store()

    with pytest.raises(ProviderResponseError, match="wasn't found"):
        await look_up(wizz(Site("29.34.0", answer), version_store=store))

    assert store.version is None


async def test_the_version_is_kept_in_redis() -> None:
    redis = FakeAsyncRedis()
    store = SavedWizzAirVersion(RedisCache(redis))
    assert await store.load() is None

    await store.save("29.34.0")
    assert await store.load() == "29.34.0"

    await redis.set(WIZZAIR_VERSION_KEY, b"garbage")
    assert await store.load() is None
    await redis.aclose()


async def test_works_without_redis() -> None:
    class DownCache:
        async def get_many(self, keys: object) -> list[bytes | None]:
            raise CacheUnavailableError("connection refused")

        async def set_many(self, entries: object) -> None:
            raise CacheUnavailableError("connection refused")

        async def aclose(self) -> None: ...

    await look_up(wizz(Site("29.34.0"), version_store=SavedWizzAirVersion(DownCache())))
