"""CachedProvider: any airline provider behind the price cache (owner, 2026-12-11).

It implements `FlightPriceProvider` itself, so the orchestrator and the itinerary
builder don't know the cache exists.

How a lookup works:
1. Read the key for every day asked for, in one batch.
2. If any day is missing, widen the missing days to the provider's fetch unit
   (`fetch_range`), fetch that unit once, and store every day in it, including days
   with no flight. A Wizz Air or easyJet fetch fills the fares and the flights keys.
3. Concurrent lookups that need the same unit wait for one fetch instead of each
   making their own.

Errors, throttling and timeouts from the provider are never cached: they propagate.

If the cache can't be reached, lookups go straight to the provider with a warning, and
the cache isn't tried again for `retry_cache_after`. A cache outage never fails a
search; a value that can't be read back is treated as a miss.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from flightsearch.cache.base import Cache, CacheUnavailableError
from flightsearch.cache.keys import (
    NATIVE_CURRENCY,
    lookup_key,
    network_key,
    routes_key,
    unit_key,
)
from flightsearch.cache.serialization import (
    CacheDataError,
    dump_legs,
    dump_network,
    dump_routes,
    load_legs,
    load_network,
    load_routes,
)
from flightsearch.cache.ttl import ROUTES_TTL, flight_ttl
from flightsearch.domain import BASE_CURRENCY, Airport, Leg, Provider
from flightsearch.logs import note_saved_lookup
from flightsearch.providers.base import CacheableProvider, Fetched, LookupKind
from flightsearch.providers.http import utc_now
from flightsearch.reference import AirportRepository

logger = logging.getLogger(__name__)

RETRY_CACHE_AFTER = timedelta(seconds=30)


@dataclass
class _Unit:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


class CachedProvider:
    """Wraps a provider with the cache. It doesn't own either: close them yourself."""

    def __init__(
        self,
        provider: CacheableProvider,
        cache: Cache,
        airports: AirportRepository,
        *,
        clock: Callable[[], datetime] = utc_now,
        retry_cache_after: timedelta = RETRY_CACHE_AFTER,
    ) -> None:
        self._provider = provider
        self._cache = cache
        self._airports = airports
        self._clock = clock
        self._retry_cache_after = retry_cache_after
        self._cache_down_until: datetime | None = None
        self._units: dict[str, _Unit] = {}
        self._has_network: bool | None = None  # unknown until the first route lookup

    @property
    def provider(self) -> Provider:
        return self._provider.provider

    @property
    def lists_every_flight(self) -> bool:
        return self._provider.lists_every_flight

    # --- FlightPriceProvider -----------------------------------------------------------

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = BASE_CURRENCY,
        *,
        refresh: bool = False,
    ) -> list[Leg]:
        """The cheapest flight of each day, from the cache where possible.

        `refresh` skips the cache for these days, fetches again and overwrites them
        (the "refresh before booking" button).
        """
        by_day = await self._lookup(
            LookupKind.FARES, origin, destination, date_from, date_to, currency, refresh
        )
        return [leg for day in sorted(by_day) for leg in by_day[day]]

    async def get_flights_for_day(
        self,
        origin: Airport,
        destination: Airport,
        day: date,
        *,
        refresh: bool = False,
    ) -> list[Leg]:
        by_day = await self._lookup(
            LookupKind.FLIGHTS, origin, destination, day, day, BASE_CURRENCY, refresh
        )
        return by_day.get(day, [])

    async def get_routes(self, origin: Airport, *, refresh: bool = False) -> list[str]:
        """Direct destinations from `origin`. Airlines that list the whole network in one
        request (Wizz Air, easyJet) are cached as one entry; Ryanair per origin."""
        if self._has_network is not False:
            network = await self._network(refresh)
            if network is not None:
                return network.get(origin.iata, [])

        key = routes_key(self.provider, origin)
        if not refresh:
            raw = (await self._get([key]))[0]
            if raw is not None:
                try:
                    routes = load_routes(raw)
                except CacheDataError as exc:
                    logger.warning("Ignoring unreadable cache entry %s: %s", key, exc)
                else:
                    note_saved_lookup(self.provider)
                    return routes
        routes = await self._provider.get_routes(origin)
        await self._set({key: (dump_routes(routes), ROUTES_TTL)})
        return routes

    # --- Flight lookups ----------------------------------------------------------------

    async def _lookup(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str,
        refresh: bool,
    ) -> dict[date, list[Leg]]:
        """Each day's legs, keyed by departure date. Days with no flight map to []."""
        if date_to < date_from:
            raise ValueError(
                f"date_to ({date_to.isoformat()}) is before date_from ({date_from.isoformat()})"
            )
        key_currency = currency if self._provider.quotes_requested_currency else NATIVE_CURRENCY
        days = _days(date_from, date_to)

        def keys_for(some_days: Sequence[date]) -> list[str]:
            return [
                lookup_key(kind, self.provider, origin, destination, key_currency, day)
                for day in some_days
            ]

        by_day = {} if refresh else await self._read_days(days, keys_for(days))
        missing = [day for day in days if day not in by_day]
        if not missing:
            note_saved_lookup(self.provider)
            return by_day

        start, end = self._provider.fetch_range(kind, missing[0], missing[-1])
        unit = unit_key(kind, self.provider, origin, destination, key_currency, start, end)
        async with self._single_flight(unit):
            if not refresh:  # another lookup may have fetched this unit while we waited
                by_day.update(await self._read_days(missing, keys_for(missing)))
                missing = [day for day in days if day not in by_day]
            if missing:
                fetched = await self._provider.fetch(
                    kind, origin, destination, start, end, currency
                )
                stored = await self._store(fetched, origin, destination, key_currency)
                for day in missing:
                    if day in stored[kind]:
                        by_day[day] = stored[kind][day]
            else:
                note_saved_lookup(self.provider)
        return by_day

    async def _read_days(self, days: Sequence[date], keys: list[str]) -> dict[date, list[Leg]]:
        found: dict[date, list[Leg]] = {}
        for day, key, raw in zip(days, keys, await self._get(keys), strict=True):
            if raw is None:
                continue
            try:
                found[day] = load_legs(raw, self._airports)
            except CacheDataError as exc:
                logger.warning("Ignoring unreadable cache entry %s: %s", key, exc)
        return found

    async def _store(
        self, fetched: Fetched, origin: Airport, destination: Airport, key_currency: str
    ) -> dict[LookupKind, dict[date, list[Leg]]]:
        """Cache every day of the fetched unit, for every kind it produced."""
        today = self._clock().date()
        stored: dict[LookupKind, dict[date, list[Leg]]] = {kind: {} for kind in LookupKind}
        entries: dict[str, tuple[bytes, timedelta]] = {}
        for kind in LookupKind:
            legs = fetched.legs(kind)
            if legs is None:
                continue
            by_day: dict[date, list[Leg]] = {day: [] for day in _days(fetched.start, fetched.end)}
            for leg in legs:
                by_day.setdefault(leg.departure.date(), []).append(leg)
            for day, day_legs in by_day.items():
                key = lookup_key(kind, self.provider, origin, destination, key_currency, day)
                entries[key] = (dump_legs(day_legs), flight_ttl(day, today))
            stored[kind] = by_day
        await self._set(entries)
        return stored

    @asynccontextmanager
    async def _single_flight(self, unit: str) -> AsyncIterator[None]:
        """One fetch per unit at a time within this process (owner, 2026-12-11)."""
        entry = self._units.setdefault(unit, _Unit())
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0:
                del self._units[unit]

    # --- Routes ------------------------------------------------------------------------

    async def _network(self, refresh: bool) -> dict[str, list[str]] | None:
        """The whole network, or None if the airline doesn't list it. Concurrent lookups
        share one fetch: a search asks for several airports' routes at once."""
        async with self._single_flight(network_key(self.provider)):
            return await self._load_network(refresh)

    async def _load_network(self, refresh: bool) -> dict[str, list[str]] | None:
        key = network_key(self.provider)
        if not refresh:  # also on the first lookup, while _has_network is still unknown
            raw = (await self._get([key]))[0]
            if raw is not None:
                try:
                    network = load_network(raw)
                except CacheDataError as exc:
                    logger.warning("Ignoring unreadable cache entry %s: %s", key, exc)
                else:
                    note_saved_lookup(self.provider)
                    return network
        fetched = await self._provider.get_route_network()
        self._has_network = fetched is not None
        if fetched is not None:
            await self._set({key: (dump_network(fetched), ROUTES_TTL)})
        return fetched

    # --- Talking to the cache ----------------------------------------------------------

    async def _get(self, keys: list[str]) -> list[bytes | None]:
        """The cached values, or all misses while the cache is unavailable."""
        if self._cache_is_down():
            return [None] * len(keys)
        try:
            return await self._cache.get_many(keys)
        except CacheUnavailableError as exc:
            self._mark_cache_down(exc)
            return [None] * len(keys)

    async def _set(self, entries: Mapping[str, tuple[bytes, timedelta]]) -> None:
        if self._cache_is_down():
            return
        try:
            await self._cache.set_many(entries)
        except CacheUnavailableError as exc:
            self._mark_cache_down(exc)

    def _cache_is_down(self) -> bool:
        return self._cache_down_until is not None and self._clock() < self._cache_down_until

    def _mark_cache_down(self, exc: CacheUnavailableError) -> None:
        self._cache_down_until = self._clock() + self._retry_cache_after
        logger.warning(
            "Cache unavailable (%s); searching %s without it, retrying in %.0f s",
            exc,
            self.provider,
            self._retry_cache_after.total_seconds(),
        )


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
