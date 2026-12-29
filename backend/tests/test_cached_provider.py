import asyncio
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from fakeredis import FakeAsyncRedis

from flightsearch.cache import CachedProvider, CacheUnavailableError, RedisCache
from flightsearch.domain import Airport, Leg, Money, PriceConfidence, Provider
from flightsearch.logs import count_saved_lookups
from flightsearch.providers import (
    CacheableProvider,
    Fetched,
    FlightPriceProvider,
    LookupKind,
    ProviderUnavailableError,
)
from flightsearch.providers.ryanair.provider import month_bounds
from flightsearch.reference import InMemoryAirportRepository

AIRPORTS = InMemoryAirportRepository.load_default()
SOF, STN = AIRPORTS.get("SOF"), AIRPORTS.get("STN")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeAirline:
    """A provider with a month-sized fetch unit and a flight on chosen days."""

    provider = Provider.RYANAIR
    lists_every_flight = True

    def __init__(
        self,
        *,
        flight_days: Sequence[date] = (),
        quotes_requested_currency: bool = True,
        fills_both: bool = False,
        network: dict[str, list[str]] | None = None,
    ) -> None:
        self.flight_days = set(flight_days)
        self.quotes_requested_currency = quotes_requested_currency
        self.fills_both = fills_both
        self.network = network
        self.price = Decimal("20.00")
        self.fail = False
        self.gate: asyncio.Event | None = None
        self.fetches: list[tuple[LookupKind, date, date, str]] = []
        self.route_calls = 0
        self.network_calls = 0

    def fetch_range(self, kind: LookupKind, date_from: date, date_to: date) -> tuple[date, date]:
        return month_bounds(date_from, date_to)

    async def fetch(
        self,
        kind: LookupKind,
        origin: Airport,
        destination: Airport,
        start: date,
        end: date,
        currency: str = "EUR",
    ) -> Fetched:
        self.fetches.append((kind, start, end, currency))
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise ProviderUnavailableError(self.provider, "down")
        legs = [self.leg(day, currency) for day in sorted(self.flight_days) if start <= day <= end]
        if self.fills_both:
            return Fetched(start, end, fares=legs, flights=legs)
        if kind is LookupKind.FARES:
            return Fetched(start, end, fares=legs)
        return Fetched(start, end, flights=legs)

    def leg(self, day: date, currency: str) -> Leg:
        departure = datetime.combine(day, time(10, 0), tzinfo=SOF.timezone)
        return Leg(
            provider=self.provider,
            airline="FR",
            flight_number="FR1",
            origin=SOF,
            destination=STN,
            departure=departure,
            arrival=(departure + timedelta(minutes=200)).astimezone(STN.timezone),
            price=Money(self.price, currency),
            price_confidence=PriceConfidence.EXACT,
            booking_url=None,
            fetched_at=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
        )

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = "EUR",
    ) -> list[Leg]:
        raise AssertionError("the cache should only call fetch")

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        raise AssertionError("the cache should only call fetch")

    async def get_routes(self, origin: Airport) -> list[str]:
        self.route_calls += 1
        return ["STN"]

    async def get_route_network(self) -> dict[str, list[str]] | None:
        self.network_calls += 1
        return self.network


class DownCache:
    """A cache that's never reachable, counting how often it's tried."""

    def __init__(self) -> None:
        self.attempts = 0

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        self.attempts += 1
        raise CacheUnavailableError("connection refused")

    async def set_many(self, entries: Mapping[str, tuple[bytes, timedelta]]) -> None:
        self.attempts += 1
        raise CacheUnavailableError("connection refused")

    async def aclose(self) -> None:
        pass


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis()
    yield client
    await client.aclose()


def wrap(airline: FakeAirline, redis: FakeAsyncRedis, clock: Clock | None = None) -> CachedProvider:
    return CachedProvider(airline, RedisCache(redis), AIRPORTS, clock=clock or Clock())


JAN = [date(2027, 1, day) for day in (5, 12, 21, 28)]


def test_satisfies_the_interfaces(redis: FakeAsyncRedis) -> None:
    airline: CacheableProvider = FakeAirline()
    cached: FlightPriceProvider = CachedProvider(airline, RedisCache(redis), AIRPORTS)

    assert cached.provider is Provider.RYANAIR
    assert cached.lists_every_flight is True


# --- Fetch units -----------------------------------------------------------------------


async def test_a_miss_fetches_the_whole_unit_once(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)

    legs = await cached.get_daily_fares(SOF, STN, date(2027, 1, 10), date(2027, 1, 15))

    assert [leg.departure.date() for leg in legs] == [date(2027, 1, 12)]
    assert airline.fetches == [(LookupKind.FARES, date(2027, 1, 1), date(2027, 1, 31), "EUR")]


async def test_other_days_of_the_unit_are_then_cached(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 10), date(2027, 1, 15))

    legs = await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    assert [leg.departure.date() for leg in legs] == JAN
    assert len(airline.fetches) == 1


async def test_the_cache_is_shared_between_processes(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    await wrap(airline, redis).get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    legs = await wrap(airline, redis).get_daily_fares(
        SOF, STN, date(2027, 1, 20), date(2027, 1, 22)
    )

    assert [leg.departure.date() for leg in legs] == [date(2027, 1, 21)]
    assert legs[0].price == Money(Decimal("20.00"), "EUR")
    assert len(airline.fetches) == 1


async def test_only_the_missing_days_are_widened(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    await cached.get_daily_fares(SOF, STN, date(2027, 1, 30), date(2027, 2, 2))

    assert airline.fetches[-1][1:3] == (date(2027, 2, 1), date(2027, 2, 28))


async def test_days_without_flights_are_cached(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline()  # a route with no flights at all
    cached = wrap(airline, redis)

    assert await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31)) == []
    assert await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31)) == []
    assert len(airline.fetches) == 1


async def test_errors_are_not_cached(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    airline.fail = True
    cached = wrap(airline, redis)

    with pytest.raises(ProviderUnavailableError):
        await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))
    airline.fail = False
    legs = await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    assert len(legs) == 4
    assert len(airline.fetches) == 2


async def test_refresh_fetches_again_and_overwrites(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))
    airline.price = Decimal("99.00")

    fresh = await cached.get_daily_fares(
        SOF, STN, date(2027, 1, 21), date(2027, 1, 21), refresh=True
    )
    later = await cached.get_daily_fares(SOF, STN, date(2027, 1, 5), date(2027, 1, 5))

    assert fresh[0].price == Money(Decimal("99.00"), "EUR")
    assert later[0].price == Money(Decimal("99.00"), "EUR")  # the whole unit was rewritten
    assert len(airline.fetches) == 2


async def test_rejects_a_backwards_range(redis: FakeAsyncRedis) -> None:
    with pytest.raises(ValueError, match="before"):
        await wrap(FakeAirline(), redis).get_daily_fares(
            SOF, STN, date(2027, 1, 2), date(2027, 1, 1)
        )


# --- Keys and expiry -------------------------------------------------------------------


async def test_each_day_expires_by_days_until_departure(redis: FakeAsyncRedis) -> None:
    cached = wrap(FakeAirline(), redis)  # today is 2026-12-12

    await cached.get_daily_fares(SOF, STN, date(2026, 12, 13), date(2026, 12, 13))

    soon = await redis.pttl("v1:fares:ryanair:SOF:STN:EUR:2026-12-13")
    later = await redis.pttl("v1:fares:ryanair:SOF:STN:EUR:2026-12-31")  # 19 days away
    assert 0 < soon <= 15 * 60 * 1000
    assert 15 * 60 * 1000 < later <= 90 * 60 * 1000


async def test_currencies_are_cached_separately(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)

    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31), "EUR")
    usd = await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31), "USD")

    assert {leg.price.currency for leg in usd if leg.price} == {"USD"}
    assert len(airline.fetches) == 2


async def test_a_provider_that_ignores_currency_shares_one_key(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN, quotes_requested_currency=False)
    cached = wrap(airline, redis)

    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31), "EUR")
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31), "USD")

    assert len(airline.fetches) == 1
    assert await redis.exists("v1:fares:ryanair:SOF:STN:native:2027-01-21")


# --- Fares and flights -----------------------------------------------------------------


async def test_one_fetch_can_fill_fares_and_flights(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN, fills_both=True)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    flights = await cached.get_flights_for_day(SOF, STN, date(2027, 1, 21))

    assert [leg.departure.date() for leg in flights] == [date(2027, 1, 21)]
    assert len(airline.fetches) == 1


async def test_flights_have_their_own_fetch_when_needed(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    flights = await cached.get_flights_for_day(SOF, STN, date(2027, 1, 21))
    again = await cached.get_flights_for_day(SOF, STN, date(2027, 1, 28))

    assert len(flights) == len(again) == 1
    assert [fetch[0] for fetch in airline.fetches] == [LookupKind.FARES, LookupKind.FLIGHTS]


async def test_a_day_without_flights_is_empty(redis: FakeAsyncRedis) -> None:
    cached = wrap(FakeAirline(flight_days=JAN), redis)

    assert await cached.get_flights_for_day(SOF, STN, date(2027, 1, 6)) == []


# --- Concurrent lookups ----------------------------------------------------------------


async def test_concurrent_lookups_share_one_fetch(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(flight_days=JAN)
    airline.gate = asyncio.Event()
    cached = wrap(airline, redis)

    first = asyncio.create_task(
        cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 10))
    )
    second = asyncio.create_task(
        cached.get_daily_fares(SOF, STN, date(2027, 1, 20), date(2027, 1, 31))
    )
    await asyncio.sleep(0.01)
    airline.gate.set()

    assert len(await first) == 1
    assert len(await second) == 2
    assert len(airline.fetches) == 1


# --- The cache being down --------------------------------------------------------------


async def test_searches_without_the_cache_when_it_is_down(
    caplog: pytest.LogCaptureFixture,
) -> None:
    airline = FakeAirline(flight_days=JAN)
    cache = DownCache()
    clock = Clock()
    cached = CachedProvider(airline, cache, AIRPORTS, clock=clock)

    with caplog.at_level(logging.WARNING):
        first = await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))
        second = await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    assert len(first) == len(second) == 4
    assert len(airline.fetches) == 2
    assert cache.attempts == 1  # not tried again straight away
    assert caplog.text.count("Cache unavailable") == 1


async def test_the_cache_is_tried_again_later() -> None:
    airline = FakeAirline(flight_days=JAN)
    cache = DownCache()
    clock = Clock()
    cached = CachedProvider(airline, cache, AIRPORTS, clock=clock)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    clock.now += timedelta(seconds=31)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))

    assert cache.attempts == 2


async def test_an_unreadable_entry_is_a_miss(
    redis: FakeAsyncRedis, caplog: pytest.LogCaptureFixture
) -> None:
    airline = FakeAirline(flight_days=JAN)
    cached = wrap(airline, redis)
    await cached.get_daily_fares(SOF, STN, date(2027, 1, 1), date(2027, 1, 31))
    await redis.set("v1:fares:ryanair:SOF:STN:EUR:2027-01-21", b"garbage")

    with caplog.at_level(logging.WARNING):
        legs = await cached.get_daily_fares(SOF, STN, date(2027, 1, 21), date(2027, 1, 21))

    assert len(legs) == 1
    assert len(airline.fetches) == 2
    assert "unreadable" in caplog.text


# --- Routes ----------------------------------------------------------------------------


async def test_a_whole_network_is_cached_as_one_entry(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(network={"SOF": ["LTN", "STN"], "VAR": ["LTN"]})

    assert await wrap(airline, redis).get_routes(SOF) == ["LTN", "STN"]
    assert await wrap(airline, redis).get_routes(AIRPORTS.get("VAR")) == ["LTN"]
    assert await wrap(airline, redis).get_routes(STN) == []
    assert airline.network_calls == 1
    assert airline.route_calls == 0
    assert 0 < await redis.pttl("v1:network:ryanair") <= 24 * 3600 * 1000


async def test_routes_without_a_network_are_cached_per_origin(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline()  # no whole-network listing, like Ryanair
    cached = wrap(airline, redis)

    assert await cached.get_routes(SOF) == ["STN"]
    assert await cached.get_routes(SOF) == ["STN"]
    assert airline.route_calls == 1
    assert airline.network_calls == 1  # asked once, then remembered
    assert await redis.exists("v1:routes:ryanair:SOF")


async def test_refreshing_routes_fetches_again(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(network={"SOF": ["STN"]})
    cached = wrap(airline, redis)
    await cached.get_routes(SOF)

    await cached.get_routes(SOF, refresh=True)

    assert airline.network_calls == 2


async def test_concurrent_route_lookups_share_one_network_fetch(redis: FakeAsyncRedis) -> None:
    airline = FakeAirline(network={"SOF": ["STN"], "STN": ["SOF"]})
    cached = CachedProvider(airline, RedisCache(redis), AIRPORTS, clock=Clock())

    routes = tuple(await asyncio.gather(cached.get_routes(SOF), cached.get_routes(STN)))

    assert routes == (["STN"], ["SOF"])
    assert airline.network_calls == 1


@pytest.mark.parametrize("network", [None, {"SOF": ["STN"]}])
async def test_counts_the_lookups_that_needed_no_request(
    redis: FakeAsyncRedis, network: dict[str, list[str]] | None
) -> None:
    airline = FakeAirline(flight_days=[date(2027, 1, 5)], network=network)
    provider = CachedProvider(airline, RedisCache(redis), AIRPORTS, clock=Clock())
    day = date(2027, 1, 5)
    saved = count_saved_lookups()

    await provider.get_routes(SOF)
    await provider.get_daily_fares(SOF, STN, day, day)
    assert saved.total() == 0

    await provider.get_routes(SOF)
    await provider.get_daily_fares(SOF, STN, day, day)
    assert saved == {Provider.RYANAIR: 2}

    await provider.get_daily_fares(SOF, STN, day, day, refresh=True)
    assert saved.total() == 2
