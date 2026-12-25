"""The interface every airline adapter implements, and the errors adapters raise."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from flightsearch.domain import BASE_CURRENCY, Airport, Leg, Provider


class ProviderError(Exception):
    """Base class for a provider lookup that failed."""

    def __init__(self, provider: Provider, message: str) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider


class ProviderUnavailableError(ProviderError):
    """Network failure, server error or rate limiting that persisted through every retry."""


class ProviderThrottledError(ProviderUnavailableError):
    """The provider told us to slow down (HTTP 429) or blocked us (HTTP 403).

    `retry_after` is how many seconds the adapter will refuse to send requests for.
    """

    def __init__(self, provider: Provider, message: str, *, retry_after: float) -> None:
        super().__init__(provider, message)
        self.retry_after = retry_after


class ProviderRequestError(ProviderError):
    """The provider rejected the request (a 4xx other than 429). Retrying won't help."""


class ProviderResponseError(ProviderError):
    """The response wasn't in the expected shape: the endpoint has probably changed."""


class FlightPriceProvider(Protocol):
    """One airline's data, behind the same interface for every airline.

    Airports are passed as `Airport` objects, not codes, because providers return local
    times without an offset and need each airport's time zone to interpret them.
    """

    @property
    def provider(self) -> Provider: ...

    @property
    def lists_every_flight(self) -> bool:
        """Whether `get_flights_for_day` returns every departure that day.

        False when the airline only lets us see the cheapest flight of each day
        (easyJet), so callers and the UI mustn't read a short list as "no other flights".
        """
        ...

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = BASE_CURRENCY,
    ) -> list[Leg]:
        """The cheapest flight of each day departing between the two dates, inclusive."""
        ...

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        """Every departure that day; prices may be unknown (`PriceConfidence.CHECK`)."""
        ...

    async def get_routes(self, origin: Airport) -> list[str]:
        """IATA codes of the destinations served from `origin`."""
        ...


class RefreshableProvider(FlightPriceProvider, Protocol):
    """A provider that may answer from saved prices, and can be told not to.

    This is what the orchestrator uses; `CachedProvider` implements it.
    """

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
        """As in `FlightPriceProvider`; `refresh` asks the airline again."""
        ...


# --- What the cache needs from a provider ----------------------------------------------


class LookupKind(StrEnum):
    """The two kinds of flight lookup the cache stores, one key per route per day."""

    FARES = "fares"  # `get_daily_fares`: the cheapest flight of each day
    FLIGHTS = "flights"  # `get_flights_for_day`: every departure of each day


@dataclass(frozen=True, slots=True)
class Fetched:
    """The result of one fetch unit, ready to be cached day by day.

    `start` to `end` (inclusive) is the range the result is complete for: a day in it
    with no legs had no flight. `fares` and `flights` are None when this fetch didn't
    produce that kind; one Wizz Air or easyJet request produces both.
    """

    start: date
    end: date
    fares: list[Leg] | None = None
    flights: list[Leg] | None = None

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"end ({self.end}) is before start ({self.start})")
        if self.fares is None and self.flights is None:
            raise ValueError("A fetch must produce fares, flights or both")

    def legs(self, kind: LookupKind) -> list[Leg] | None:
        return self.fares if kind is LookupKind.FARES else self.flights


class CacheableProvider(FlightPriceProvider, Protocol):
    """A provider that tells the cache how it fetches, so a miss costs one request.

    Each airline has a natural request size (Ryanair a month, Wizz Air 42 days, easyJet
    the whole schedule). The cache widens a miss to that unit with `fetch_range`, calls
    `fetch` once and stores every day it got back (owner, 2026-12-11).
    """

    @property
    def quotes_requested_currency(self) -> bool:
        """False when prices always come in the airline's own currency (Wizz Air)."""
        ...

    def fetch_range(self, kind: LookupKind, date_from: date, date_to: date) -> tuple[date, date]:
        """The range one fetch unit covers, widened from the days the cache is missing."""
        ...

    async def fetch(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        start: date,
        end: date,
        currency: str = BASE_CURRENCY,
    ) -> Fetched:
        """Fetch one unit, as returned by `fetch_range`, without filtering it down."""
        ...

    async def get_route_network(self) -> dict[str, list[str]] | None:
        """Every origin's direct destinations, when one request returns the whole network.

        None when routes come one origin at a time (Ryanair): the cache then stores
        `get_routes` per origin instead.
        """
        ...
