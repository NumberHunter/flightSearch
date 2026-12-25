"""The interface the price cache is written against, so the store can be swapped."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Protocol


class CacheUnavailableError(Exception):
    """The cache couldn't be reached. Callers carry on without it (owner, 2026-12-11)."""


class Cache(Protocol):
    """A key-value store with a time to live per key. Values are bytes.

    Implementations raise `CacheUnavailableError` when the store can't be reached,
    never their own connection errors, so callers have one thing to catch.
    """

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        """The value of each key, in order; None for a missing or expired key."""
        ...

    async def set_many(self, entries: Mapping[str, tuple[bytes, timedelta]]) -> None:
        """Store each key's value with its own time to live."""
        ...

    async def aclose(self) -> None: ...
