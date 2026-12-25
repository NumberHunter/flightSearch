import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from flightsearch.domain import Provider
from flightsearch.providers import (
    FlightPriceProvider,
    LookupKind,
    ProviderRequestError,
    ProviderResponseError,
    ProviderThrottledError,
    ProviderUnavailableError,
    RateLimiter,
)
from flightsearch.providers.ryanair import RyanairProvider
from flightsearch.providers.ryanair.provider import month_starts, retry_after_seconds
from flightsearch.reference import InMemoryAirportRepository

FIXTURES = Path(__file__).parent / "fixtures" / "ryanair"
AIRPORTS = InMemoryAirportRepository.load_default()
SOF = AIRPORTS.get("SOF")
BGY = AIRPORTS.get("BGY")
URL = "https://www.ryanair.com/api/farfnd/v4/oneWayFares/SOF/BGY/cheapestPerDay"
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)

DECEMBER = json.loads(
    (FIXTURES / "cheapest_per_day_SOF_BGY_2026-12.json").read_text(encoding="utf-8")
)
NOVEMBER = {
    "outbound": {
        "fares": [
            {
                "day": f"2026-11-{day}",
                "departureDate": f"2026-11-{day}T11:30:00",
                "arrivalDate": f"2026-11-{day}T12:35:00",
                "price": {"value": 20.99, "currencyCode": "EUR"},
                "soldOut": False,
                "unavailable": False,
            }
            for day in (28, 29, 30)
        ]
    }
}
BY_MONTH = {"2026-11-01": NOVEMBER, "2026-12-01": DECEMBER}


def by_month(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=BY_MONTH[request.url.params["outboundMonthOfDate"]])


@pytest.fixture
async def ryanair() -> AsyncIterator[RyanairProvider]:
    async with httpx.AsyncClient() as client:
        yield RyanairProvider(
            client, rate_limiter=RateLimiter(0), backoff_seconds=0, clock=lambda: NOW
        )


def test_satisfies_the_provider_interface() -> None:
    provider: FlightPriceProvider = RyanairProvider(httpx.AsyncClient())
    assert provider.provider is Provider.RYANAIR


# --- get_daily_fares -------------------------------------------------------------------


async def test_fetches_one_month(ryanair: RyanairProvider, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(URL).mock(side_effect=by_month)

    legs = await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))

    assert len(legs) == 24
    assert route.call_count == 1
    params = route.calls.last.request.url.params
    assert params["outboundMonthOfDate"] == "2026-12-01"
    assert params["currency"] == "EUR"
    assert all(leg.fetched_at == NOW for leg in legs)


async def test_spans_months_and_keeps_only_the_requested_days(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(side_effect=by_month)

    legs = await ryanair.get_daily_fares(SOF, BGY, date(2026, 11, 29), date(2026, 12, 3))

    assert route.call_count == 2
    # 29 and 30 Nov, then 1 and 3 Dec (no flight on the 2nd).
    assert [leg.departure.date() for leg in legs] == [
        date(2026, 11, 29),
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2026, 12, 3),
    ]


async def test_rejects_a_backwards_date_range(ryanair: RyanairProvider) -> None:
    with pytest.raises(ValueError, match="before"):
        await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 3), date(2026, 12, 1))


# --- Failures --------------------------------------------------------------------------


def responses(*items: httpx.Response | Exception) -> Callable[[httpx.Request], Any]:
    queue = list(items)

    def respond(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return respond


async def test_retries_server_errors_and_network_failures(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(
        side_effect=responses(
            httpx.Response(503),
            httpx.ConnectError("connection refused"),
            httpx.Response(200, json=DECEMBER),
        )
    )

    legs = await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))

    assert len(legs) == 24
    assert route.call_count == 3


async def test_gives_up_after_the_last_attempt(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(503))

    with pytest.raises(ProviderUnavailableError, match="HTTP 503"):
        await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))
    assert route.call_count == 3


async def test_does_not_retry_a_rejected_request(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(400))

    with pytest.raises(ProviderRequestError, match="HTTP 400"):
        await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))
    assert route.call_count == 1


async def test_rejects_a_response_that_isnt_json(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, text="<html>Blocked</html>"))

    with pytest.raises(ProviderResponseError, match="JSON"):
        await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))


# --- get_flights_for_day and get_routes ------------------------------------------------

SCHEDULE_URL = "https://www.ryanair.com/api/timtbl/3/schedules/SOF/BGY/years/2026/months/12"
ROUTES_URL = "https://www.ryanair.com/api/views/locate/searchWidget/routes/en/airport/SOF"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


async def test_flights_for_day_returns_only_that_days_flights(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(SCHEDULE_URL).mock(
        return_value=httpx.Response(200, json=fixture("schedule_SOF_BGY_2026-12.json"))
    )

    legs = await ryanair.get_flights_for_day(SOF, BGY, date(2026, 12, 14))

    assert route.call_count == 1
    assert [leg.flight_number for leg in legs] == ["FR3438", "FR3401"]
    assert all(leg.departure.date() == date(2026, 12, 14) for leg in legs)
    assert all(leg.fetched_at == NOW for leg in legs)


async def test_flights_for_a_day_without_flights_is_empty(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SCHEDULE_URL).mock(
        return_value=httpx.Response(200, json=fixture("schedule_SOF_BGY_2026-12.json"))
    )
    assert await ryanair.get_flights_for_day(SOF, BGY, date(2026, 12, 25)) == []


async def test_routes(ryanair: RyanairProvider, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(ROUTES_URL).mock(
        return_value=httpx.Response(200, json=fixture("routes_SOF.json"))
    )

    codes = await ryanair.get_routes(SOF)

    assert route.call_count == 1
    assert len(codes) == 46
    assert "BGY" in codes


async def test_routes_are_retried_like_every_other_request(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(ROUTES_URL).mock(
        side_effect=responses(
            httpx.Response(502), httpx.Response(200, json=fixture("routes_VAR.json"))
        )
    )
    assert await ryanair.get_routes(SOF) == ["FMM", "KRK", "KTW"]
    assert route.call_count == 2


async def test_an_airport_ryanair_doesnt_serve_has_no_routes(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ROUTES_URL).respond(404)
    home = respx_mock.get(ROUTES_URL.replace("SOF", "DUB")).respond(json=fixture("routes_VAR.json"))

    assert await ryanair.get_routes(SOF) == []
    assert await ryanair.get_routes(SOF) == []
    assert home.call_count == 1  # the endpoint is only checked once


async def test_no_extra_check_once_a_route_list_has_loaded(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(ROUTES_URL).mock(
        side_effect=responses(
            httpx.Response(200, json=fixture("routes_SOF.json")), httpx.Response(404)
        )
    )

    assert len(await ryanair.get_routes(SOF)) == 46
    assert await ryanair.get_routes(SOF) == []


async def test_a_moved_route_list_raises(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(url__startswith=ROUTES_URL.removesuffix("SOF")).respond(404)

    with pytest.raises(ProviderResponseError, match="probably moved"):
        await ryanair.get_routes(SOF)


# --- Client ownership ------------------------------------------------------------------


async def test_closes_a_client_it_created() -> None:
    async with RyanairProvider() as ryanair:
        client = ryanair._client
    assert client.is_closed


async def test_leaves_a_shared_client_open() -> None:
    async with httpx.AsyncClient() as client:
        async with RyanairProvider(client):
            pass
        assert not client.is_closed


# --- month_starts ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("date_from", "date_to", "expected"),
    [
        (date(2026, 12, 5), date(2026, 12, 20), [date(2026, 12, 1)]),
        (date(2026, 11, 29), date(2026, 12, 3), [date(2026, 11, 1), date(2026, 12, 1)]),
        (
            date(2026, 12, 31),
            date(2027, 2, 1),
            [date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)],
        ),
    ],
)
def test_month_starts(date_from: date, date_to: date, expected: list[date]) -> None:
    assert month_starts(date_from, date_to) == expected


# --- RateLimiter -----------------------------------------------------------------------


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def test_rate_limiter_spaces_out_calls() -> None:
    time = FakeTime()
    limiter = RateLimiter(1.0, clock=time.clock, sleep=time.sleep)

    await limiter.wait()  # first call goes straight through
    time.now += 0.25
    await limiter.wait()  # 0.25 s later: waits the remaining 0.75 s
    time.now += 5
    await limiter.wait()  # long after: no wait

    assert time.sleeps == [0.75]


def test_rate_limiter_rejects_a_negative_interval() -> None:
    with pytest.raises(ValueError, match="negative"):
        RateLimiter(-1)


# --- Throttling ------------------------------------------------------------------------


class Clock:
    """A wall clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def throttled_ryanair(fake_time: FakeTime, clock: Clock) -> AsyncIterator[RyanairProvider]:
    limiter = RateLimiter(0, clock=fake_time.clock, sleep=fake_time.sleep)
    async with httpx.AsyncClient() as client:
        yield RyanairProvider(client, rate_limiter=limiter, backoff_seconds=0, clock=clock)


def too_many(retry_after: str | None = None) -> httpx.Response:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return httpx.Response(429, headers=headers)


async def fetch_december(ryanair: RyanairProvider) -> list[Any]:
    return await ryanair.get_daily_fares(SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))


async def test_short_retry_after_pauses_then_retries(
    throttled_ryanair: RyanairProvider, fake_time: FakeTime, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(
        side_effect=responses(too_many("5"), httpx.Response(200, json=DECEMBER))
    )

    legs = await fetch_december(throttled_ryanair)

    assert len(legs) == 24
    assert route.call_count == 2
    assert fake_time.sleeps == [5]  # the limiter held the retry back for Retry-After


async def test_repeated_short_retry_after_ends_in_a_cooldown(
    throttled_ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=too_many("1"))

    with pytest.raises(ProviderThrottledError, match="429") as caught:
        await fetch_december(throttled_ryanair)

    assert route.call_count == 3
    assert caught.value.retry_after == 60


async def test_long_retry_after_starts_a_cooldown_without_retrying(
    throttled_ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=too_many("120"))

    with pytest.raises(ProviderThrottledError) as caught:
        await fetch_december(throttled_ryanair)

    assert route.call_count == 1
    assert caught.value.retry_after == 120


async def test_429_without_retry_after_cools_down_for_a_minute(
    throttled_ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).mock(return_value=too_many())

    with pytest.raises(ProviderThrottledError) as caught:
        await fetch_december(throttled_ryanair)
    assert caught.value.retry_after == 60


async def test_403_blocks_requests_until_the_cooldown_ends(
    throttled_ryanair: RyanairProvider, clock: Clock, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(
        side_effect=responses(httpx.Response(403), httpx.Response(200, json=DECEMBER))
    )

    with pytest.raises(ProviderThrottledError, match="403") as caught:
        await fetch_december(throttled_ryanair)
    assert caught.value.retry_after == 300

    # During the cooldown: fails at once, nothing is sent.
    clock.now += timedelta(seconds=299)
    with pytest.raises(ProviderThrottledError, match="cooling down"):
        await fetch_december(throttled_ryanair)
    assert route.call_count == 1

    # After it: requests go out again.
    clock.now += timedelta(seconds=2)
    assert len(await fetch_december(throttled_ryanair)) == 24
    assert route.call_count == 2


async def test_throttling_is_logged(
    throttled_ryanair: RyanairProvider,
    respx_mock: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(403))

    with pytest.raises(ProviderThrottledError):
        await fetch_december(throttled_ryanair)
    assert "HTTP 403" in caplog.text
    assert "300 s" in caplog.text


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("5", 5.0),
        (" 30 ", 30.0),
        ("Mon, 09 Nov 2026 12:02:00 GMT", 120.0),
        ("Mon, 09 Nov 2026 11:00:00 GMT", 0.0),  # already past
        ("soon", None),
        ("-5", None),
    ],
)
def test_retry_after_seconds(header: str | None, expected: float | None) -> None:
    assert retry_after_seconds(header, NOW) == expected


async def test_rate_limiter_pause_holds_back_the_next_call() -> None:
    time = FakeTime()
    limiter = RateLimiter(0.1, clock=time.clock, sleep=time.sleep)

    await limiter.wait()
    limiter.pause(5)
    await limiter.wait()

    assert time.sleeps == [5]


def test_rate_limiter_pause_never_shortens_a_wait() -> None:
    time = FakeTime()
    limiter = RateLimiter(0, clock=time.clock, sleep=time.sleep)
    limiter.pause(30)
    limiter.pause(5)
    assert limiter._next_allowed == time.now + 30


def test_rate_limiter_rejects_a_negative_pause() -> None:
    with pytest.raises(ValueError, match="negative"):
        RateLimiter(1).pause(-1)


# --- Fetch units for the cache ---------------------------------------------------------


def test_fetch_range_is_whole_months() -> None:
    ryanair = RyanairProvider(httpx.AsyncClient())

    assert ryanair.fetch_range(LookupKind.FARES, date(2026, 12, 10), date(2027, 2, 3)) == (
        date(2026, 12, 1),
        date(2027, 2, 28),
    )
    assert ryanair.fetch_range(LookupKind.FLIGHTS, date(2028, 2, 5), date(2028, 2, 5)) == (
        date(2028, 2, 1),
        date(2028, 2, 29),
    )
    assert ryanair.quotes_requested_currency is True


async def test_fetch_fares_returns_the_whole_unit(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).mock(side_effect=by_month)

    fetched = await ryanair.fetch(LookupKind.FARES, SOF, BGY, date(2026, 12, 1), date(2026, 12, 31))

    assert (fetched.start, fetched.end) == (date(2026, 12, 1), date(2026, 12, 31))
    assert fetched.fares is not None
    assert len(fetched.fares) == 24
    assert fetched.flights is None


async def test_fetch_flights_returns_the_whole_month_of_timetable(
    ryanair: RyanairProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SCHEDULE_URL).mock(
        return_value=httpx.Response(200, json=fixture("schedule_SOF_BGY_2026-12.json"))
    )

    fetched = await ryanair.fetch(
        LookupKind.FLIGHTS, SOF, BGY, date(2026, 12, 1), date(2026, 12, 31)
    )

    assert fetched.fares is None
    assert fetched.flights is not None
    assert len({leg.departure.date() for leg in fetched.flights}) > 1
    assert all(leg.price is None for leg in fetched.flights)


async def test_has_no_route_network(ryanair: RyanairProvider) -> None:
    assert await ryanair.get_route_network() is None
