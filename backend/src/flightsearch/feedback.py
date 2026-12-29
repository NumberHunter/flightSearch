"""Feedback left on the page, saved in Redis for the owner to read (owner, 2026-12-27).

Each piece is its own key, `feedback:<when>-<random>`, holding readable JSON. Unlike cached
prices, feedback never expires. Clearing all of Redis deletes it; to clear only prices,
delete the keys starting with `v1:`.

The visitor's IP address is only used to find their city and to limit how often they can
send. It's never saved.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import maxminddb
from redis.asyncio import Redis
from redis.exceptions import RedisError

from flightsearch.logs import fields
from flightsearch.providers.http import utc_now

logger = logging.getLogger(__name__)

KEY_PREFIX = "feedback:"
MAX_PER_VISITOR = 5
VISITOR_PERIOD = timedelta(hours=1)
TIMEOUT_SECONDS = 2

type FindCity = Callable[[str], str | None]


class FeedbackNotSavedError(Exception):
    """Redis couldn't be reached."""


class TooMuchFeedbackError(Exception):
    """This visitor has sent several pieces of feedback already."""


class FeedbackBox:
    """Saves feedback. Counts per visitor are kept in this process only."""

    def __init__(
        self, client: Redis, find_city: FindCity, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._client = client
        self._find_city = find_city
        self._clock = clock
        self._sent: dict[str, deque[datetime]] = {}  # by IP address

    async def save(self, message: str, *, name: str | None, ip: str | None) -> None:
        now = self._clock().astimezone(UTC)
        recent = self._recent(ip or "", now)
        if len(recent) >= MAX_PER_VISITOR:
            raise TooMuchFeedbackError(
                "You've sent a lot of feedback in the last hour, thank you! Try again later."
            )
        recent.append(now)  # before saving, so requests at the same moment count too
        entry = {
            "sent_at": now.isoformat(timespec="seconds"),
            "name": name,
            "city": self._find_city(ip) if ip else None,
            "message": message,
        }
        key = f"{KEY_PREFIX}{now:%Y-%m-%dT%H-%M-%S}-{secrets.token_hex(3)}"
        try:
            await self._client.set(key, json.dumps(entry, ensure_ascii=False, indent=2))
        except (RedisError, OSError) as exc:
            recent.remove(now)
            logger.warning("Feedback not saved: %s: %s", type(exc).__name__, exc)
            raise FeedbackNotSavedError(
                "Your feedback couldn't be saved. Try again in a minute."
            ) from exc
        logger.info("Feedback saved as %s", key, extra=fields(event="feedback"))

    def _recent(self, visitor: str, now: datetime) -> deque[datetime]:
        """When this visitor sent feedback in the last hour. Forgets everything older."""
        for address, times in list(self._sent.items()):
            while times and times[0] <= now - VISITOR_PERIOD:
                times.popleft()
            if not times:
                del self._sent[address]
        return self._sent.setdefault(visitor, deque())


@asynccontextmanager
async def open_feedback_box(
    redis_url: str, city_database: Path | None
) -> AsyncIterator[FeedbackBox]:
    """Feedback saved in the real Redis. Closes everything on exit."""
    client = Redis.from_url(
        redis_url, socket_connect_timeout=TIMEOUT_SECONDS, socket_timeout=TIMEOUT_SECONDS
    )
    reader = _open_cities(city_database)
    try:
        yield FeedbackBox(client, (lambda ip: None) if reader is None else city_finder(reader))
    finally:
        if reader is not None:
            reader.close()
        await client.aclose()


def _open_cities(path: Path | None) -> maxminddb.Reader | None:
    """The city database is optional: without it, feedback is saved with no city."""
    if path is None:
        return None
    try:
        return maxminddb.open_database(path)
    except (OSError, maxminddb.InvalidDatabaseError) as exc:
        logger.warning("City database not loaded: %s", exc)
        return None


def city_finder(reader: maxminddb.Reader) -> FindCity:
    def find_city(ip: str) -> str | None:
        try:
            record = reader.get(ip)
        except (ValueError, maxminddb.InvalidDatabaseError):  # not an IP address, or a bad file
            return None
        # {"city": {"names": {"en": "Sofia"}}, ...}
        value: object = record
        for part in ("city", "names", "en"):
            value = value.get(part) if isinstance(value, dict) else None
        if not isinstance(value, str):
            return None
        # Large cities come with a district, "Sofia (g.k. Lozenets)". Only the city is kept.
        return value.partition(" (")[0] or None

    return find_city
