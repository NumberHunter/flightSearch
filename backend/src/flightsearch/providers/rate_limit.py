"""Spacing out requests to one provider, so we stay polite to unofficial endpoints."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable


class RateLimiter:
    """Lets calls through at most once every `interval` seconds, across concurrent callers.

    In-process only, which is enough while one process makes all the requests. Once
    several workers share a provider, this moves to Redis behind the same `wait()` call.
    `clock` and `sleep` are injectable so tests can run without real waiting.
    """

    def __init__(
        self,
        interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if interval < 0:
            raise ValueError(f"Rate limit interval can't be negative, got {interval}")
        self._interval = interval
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_allowed: float | None = None

    async def wait(self) -> None:
        """Return once the caller is allowed to make its request."""
        async with self._lock:
            # A loop, not a single check: `pause()` may push the next slot back while
            # we sleep, and the provider must not send the moment the old slot arrives.
            while self._next_allowed is not None and (now := self._clock()) < self._next_allowed:
                await self._sleep(self._next_allowed - now)
            self._next_allowed = self._clock() + self._interval

    def pause(self, seconds: float) -> None:
        """Hold back every request, waiting or future, for at least `seconds` from now.

        Used when the provider asks us to slow down (HTTP 429 with `Retry-After`).
        Never shortens a wait that's already longer.
        """
        if seconds < 0:
            raise ValueError(f"Pause can't be negative, got {seconds}")
        until = self._clock() + seconds
        if self._next_allowed is None or until > self._next_allowed:
            self._next_allowed = until
