"""Feedback: saved without an expiry, limited per visitor, and never with an IP address."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import maxminddb
import pytest
from fakeredis import FakeAsyncRedis, FakeServer

from flightsearch.feedback import (
    MAX_PER_VISITOR,
    FeedbackBox,
    FeedbackNotSavedError,
    TooMuchFeedbackError,
    city_finder,
    open_feedback_box,
)

IP = "203.0.113.5"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


async def test_feedback_never_expires_and_leaves_out_the_ip_address() -> None:
    async with FakeAsyncRedis(decode_responses=True) as redis:
        await FeedbackBox(redis, lambda ip: None).save("hi", name=None, ip=IP)

        [key] = await redis.keys("*")
        assert str(key).startswith("feedback:")
        assert await redis.ttl(key) == -1
        assert IP not in f"{key!r} {await redis.get(key)!r}"


async def test_the_limit_ends_after_an_hour() -> None:
    clock = Clock()
    async with FakeAsyncRedis() as redis:
        box = FeedbackBox(redis, lambda ip: None, clock=clock)
        for _ in range(MAX_PER_VISITOR):
            await box.save("hi", name=None, ip=IP)
        with pytest.raises(TooMuchFeedbackError):
            await box.save("hi", name=None, ip=IP)

        clock.now += timedelta(hours=1)
        await box.save("hi", name=None, ip=IP)


async def test_failed_saves_do_not_count_towards_the_limit() -> None:
    server = FakeServer()
    async with FakeAsyncRedis(server=server) as redis:
        box = FeedbackBox(redis, lambda ip: None)
        server.connected = False
        for _ in range(MAX_PER_VISITOR + 1):
            with pytest.raises(FeedbackNotSavedError):
                await box.save("hi", name=None, ip=IP)

        server.connected = True
        await box.save("hi", name=None, ip=IP)


class FakeReader:
    def __init__(self, record: object) -> None:
        self._record = record

    def get(self, ip: str) -> object:
        if ip == "nonsense":
            raise ValueError("not an IP address")
        return self._record


@pytest.mark.parametrize(
    ("record", "ip", "city"),
    [
        ({"city": {"names": {"en": "Sofia"}}}, IP, "Sofia"),
        ({"city": {"names": {"en": "Sofia (g.k. Lozenets)"}}}, IP, "Sofia"),
        ({"country": {"names": {"en": "Bulgaria"}}}, IP, None),
        ({"city": {"names": {"en": ""}}}, IP, None),
        (None, "10.0.0.1", None),
        ({"city": {"names": {"en": "Sofia"}}}, "nonsense", None),
    ],
)
def test_finding_a_city(record: object, ip: str, city: str | None) -> None:
    assert city_finder(cast(maxminddb.Reader, FakeReader(record)))(ip) == city


@pytest.mark.parametrize("exists", [True, False])
async def test_starts_without_a_usable_city_database(tmp_path: Path, exists: bool) -> None:
    path = tmp_path / "cities.mmdb"
    if exists:
        path.write_bytes(b"")

    async with open_feedback_box("redis://localhost:1/0", path) as box:
        assert isinstance(box, FeedbackBox)
