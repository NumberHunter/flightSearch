"""The Wizz Air API version last found to work, kept in the cache (owner, 2026-12-31)."""

from __future__ import annotations

import logging
import re

from flightsearch.cache.base import Cache, CacheUnavailableError
from flightsearch.cache.keys import WIZZAIR_VERSION_KEY
from flightsearch.cache.ttl import WIZZAIR_VERSION_TTL

logger = logging.getLogger(__name__)


class SavedWizzAirVersion:
    """A `VersionStore`. Without the cache nothing is saved, and nothing fails."""

    def __init__(self, cache: Cache) -> None:
        self._cache = cache

    async def load(self) -> str | None:
        try:
            raw = (await self._cache.get_many([WIZZAIR_VERSION_KEY]))[0]
        except CacheUnavailableError as exc:
            logger.warning("Cache unavailable (%s); no saved Wizz Air version", exc)
            return None
        if raw is None or not re.fullmatch(rb"\d+(\.\d+)+", raw):
            return None
        return raw.decode()

    async def save(self, version: str) -> None:
        try:
            await self._cache.set_many(
                {WIZZAIR_VERSION_KEY: (version.encode(), WIZZAIR_VERSION_TTL)}
            )
        except CacheUnavailableError as exc:
            logger.warning("Cache unavailable (%s); Wizz Air version %s not saved", exc, version)
