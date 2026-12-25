"""Puts the real parts together: airlines, cache, exchange rates and the orchestrator.

The one place that decides what a running app uses. The command line uses it now, and
the API will too; tests build an `Orchestrator` with fakes instead.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from flightsearch.cache import CachedProvider, RedisCache, cached_exchange_rates
from flightsearch.providers.easyjet import EasyJetProvider
from flightsearch.providers.ryanair import RyanairProvider
from flightsearch.providers.wizzair import WizzAirProvider
from flightsearch.reference import (
    InMemoryAirportGroupRepository,
    InMemoryAirportRepository,
    LocationResolver,
)
from flightsearch.search import Orchestrator
from flightsearch.settings import Settings


def load_resolver() -> LocationResolver:
    airports = InMemoryAirportRepository.load_default()
    return LocationResolver(airports, InMemoryAirportGroupRepository.load_default(airports))


@asynccontextmanager
async def open_orchestrator(settings: Settings) -> AsyncIterator[Orchestrator]:
    """An orchestrator over every airline, through the cache. Closes it all on exit."""
    airports = InMemoryAirportRepository.load_default()
    cache = RedisCache.from_url(settings.redis_url)
    try:
        async with (
            RyanairProvider() as ryanair,
            WizzAirProvider(api_version=settings.wizzair_api_version) as wizzair,
            EasyJetProvider() as easyjet,
        ):
            providers = [
                CachedProvider(provider, cache, airports)
                for provider in (ryanair, wizzair, easyjet)
            ]
            yield Orchestrator(providers, load_resolver(), partial(cached_exchange_rates, cache))
    finally:
        await cache.aclose()
