"""Keeping up with the version in Wizz Air's API address (owner, 2026-12-31).

The version changes every few days, and the old one stops working at once, with HTTP 404.
The homepage shows the new one but refuses non-browser clients. So after a 404 this tries
the versions most likely to come next, and carries on with the first that works. That
happens during the search that ran into it, so there's no gap to wait out.

- One search for the version at a time, however many lookups fail together.
- If none works, no request is sent for 30 minutes.
- If Wizz Air refuses a guess (403, 429, or server errors), it stops there.
- A version that was found is saved, so a restart starts from it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Protocol

import httpx

from flightsearch.domain import Provider
from flightsearch.providers.base import ProviderError, ProviderResponseError

# While requests keep working, this long passes before one is sent ahead of the others to
# check the version. Without that, a big search would send hundreds of requests to an old one.
RECHECK_AFTER = timedelta(minutes=5)
WAIT_AFTER_NOT_FOUND = timedelta(minutes=30)
WAIT_AFTER_REFUSED = timedelta(minutes=1)
GUESS_INTERVAL = 0.5  # seconds between guesses, on top of the usual rate limit

logger = logging.getLogger(__name__)

type Request = Callable[[str], Awaitable[httpx.Response]]


class VersionStore(Protocol):
    """Where a found version is kept between restarts. It must not raise."""

    async def load(self) -> str | None: ...

    async def save(self, version: str) -> None: ...


def parse_version(text: str) -> tuple[int, ...]:
    """For comparing: 29.9.0 is older than 29.31.0."""
    return tuple(int(part) for part in text.split("."))


def likely_next(version: str) -> list[str]:
    """The versions that could follow, likeliest first.

    Changes seen in December 2026: 29.29.0, 29.31.0, 29.31.1, 29.33.0.
    """
    major, minor, patch = (*parse_version(version), 0, 0)[:3]
    following = [
        (major, minor + 1, 0),
        (major, minor + 2, 0),
        (major, minor, patch + 1),
        (major, minor + 1, 1),
        (major, minor + 2, 1),
        (major, minor + 3, 0),
        (major, minor, patch + 2),
        (major, minor + 4, 0),
        (major, minor + 3, 1),
        (major + 1, 0, 0),
    ]
    return [".".join(map(str, parts)) for parts in following]


class ApiVersion:
    """The version in use, replaced when it stops working.

    `works` says whether a version answers with something we can read.
    """

    def __init__(
        self,
        configured: str,
        *,
        works: Callable[[str], Awaitable[bool]],
        store: VersionStore | None,
        clock: Callable[[], datetime],
        guess_interval: float = GUESS_INTERVAL,
    ) -> None:
        self._configured = configured
        self._current = configured
        self._works = works
        self._store = store
        self._clock = clock
        self._guess_interval = guess_interval
        self._lock = asyncio.Lock()
        self._loaded = False
        self._checked_at: datetime | None = None
        self._wait_until: datetime | None = None

    async def send(self, request: Request) -> httpx.Response:
        """The response to `request(version)`, sent again if the version had to change."""
        if self._needs_check():
            async with self._lock:
                if self._needs_check():  # unless another request checked while this one waited
                    return await self._send_first(request)
        version = self._current
        response = await request(version)
        if response.status_code != 404:
            self._checked_at = self._clock()
            return response
        async with self._lock:
            if self._current == version:
                await self._replace()
        return await self._send_again(request)

    def _needs_check(self) -> bool:
        return self._checked_at is None or self._clock() - self._checked_at > RECHECK_AFTER

    async def _send_first(self, request: Request) -> httpx.Response:
        """One request ahead of the others, which wait for the version to be known."""
        self._raise_if_waiting()
        if not self._loaded:
            self._loaded = True
            saved = await self._saved()
            # The setting wins if it's newer, so it can still be used to move on.
            if saved is not None and parse_version(saved) > parse_version(self._current):
                self._current = saved
        try:
            response = await request(self._current)
        except ProviderError:
            self._checked_at = self._clock()  # not about the version, so don't hold up the rest
            raise
        if response.status_code == 404:
            await self._replace()
            return await self._send_again(request)
        self._checked_at = self._clock()
        return response

    async def _send_again(self, request: Request) -> httpx.Response:
        response = await request(self._current)
        if response.status_code == 404:
            raise self._outdated()
        return response

    async def _replace(self) -> None:
        """Find a version that works, or raise. Call with the lock held."""
        self._raise_if_waiting()
        self._checked_at = None
        old = self._current
        logger.info("Wizz Air's API version %s no longer works; looking for the new one", old)
        saved = await self._saved()  # another process may have found it
        candidates = [*([saved] if saved is not None else []), *likely_next(old), self._configured]
        try:
            for number, version in enumerate(dict.fromkeys(candidates)):
                if version == old:
                    continue
                if number > 0:
                    await asyncio.sleep(self._guess_interval)
                if await self._works(version):
                    self._current = version
                    self._checked_at = self._clock()
                    logger.info("Wizz Air's API version is now %s", version)
                    if self._store is not None:
                        await self._store.save(version)
                    return
        except ProviderError:
            self._wait_until = self._clock() + WAIT_AFTER_REFUSED
            raise
        self._wait_until = self._clock() + WAIT_AFTER_NOT_FOUND
        logger.warning("Couldn't find Wizz Air's new API version, after %s", old)
        raise self._outdated()

    async def _saved(self) -> str | None:
        return await self._store.load() if self._store is not None else None

    def _raise_if_waiting(self) -> None:
        if self._wait_until is not None and self._clock() < self._wait_until:
            raise self._outdated()

    def _outdated(self) -> ProviderResponseError:
        return ProviderResponseError(
            Provider.WIZZAIR,
            f"API version {self._current} no longer works, and the new one wasn't found. "
            "Find it in the apiUrl on wizzair.com's homepage and set WIZZAIR_API_VERSION to it",
        )
