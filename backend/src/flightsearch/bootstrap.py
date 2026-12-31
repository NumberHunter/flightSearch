"""Puts the real parts together: airlines, cache, exchange rates and the orchestrator.

The one place that decides what a running app uses, for the command line and the API.
Tests build an `Orchestrator` with fakes instead.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache, partial

from flightsearch.cache import (
    CachedProvider,
    RedisCache,
    SavedWizzAirVersion,
    cached_exchange_rates,
)
from flightsearch.providers.easyjet import EasyJetProvider
from flightsearch.providers.ryanair import RyanairProvider
from flightsearch.providers.wizzair import WizzAirProvider
from flightsearch.reference import (
    AirportGroupRepository,
    AirportRepository,
    InMemoryAirportGroupRepository,
    InMemoryAirportRepository,
    LocationResolver,
)
from flightsearch.search import Orchestrator
from flightsearch.settings import Settings


@dataclass(frozen=True, slots=True)
class ReferenceData:
    airports: AirportRepository
    groups: AirportGroupRepository
    resolver: LocationResolver


@cache
def load_reference_data() -> ReferenceData:
    """The airports and groups shipped with the app, read once."""
    airports = InMemoryAirportRepository.load_default()
    groups = InMemoryAirportGroupRepository.load_default(airports)
    return ReferenceData(airports, groups, LocationResolver(airports, groups))


@asynccontextmanager
async def open_orchestrator(settings: Settings) -> AsyncIterator[Orchestrator]:
    """An orchestrator over every airline, through the cache. Closes it all on exit."""
    reference = load_reference_data()
    redis = RedisCache.from_url(settings.redis_url)
    try:
        async with (
            RyanairProvider() as ryanair,
            WizzAirProvider(
                api_version=settings.wizzair_api_version,
                version_store=SavedWizzAirVersion(redis),
            ) as wizzair,
            EasyJetProvider() as easyjet,
        ):
            providers = [
                CachedProvider(provider, redis, reference.airports)
                for provider in (ryanair, wizzair, easyjet)
            ]
            yield Orchestrator(providers, reference.resolver, partial(cached_exchange_rates, redis))
    finally:
        await redis.aclose()
