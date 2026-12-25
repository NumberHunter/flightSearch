import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from flightsearch.domain import Money, PriceConfidence, Provider
from flightsearch.providers import (
    FlightPriceProvider,
    LookupKind,
    ProviderRequestError,
    ProviderResponseError,
    ProviderThrottledError,
    RateLimiter,
)
from flightsearch.providers.easyjet import EasyJetProvider
from flightsearch.reference import InMemoryAirportRepository

FIXTURES = Path(__file__).parent / "fixtures" / "easyjet"
AIRPORTS = InMemoryAirportRepository.load_default()
SOF, LGW, BOJ, VAR = (AIRPORTS.get(code) for code in ("SOF", "LGW", "BOJ", "VAR"))
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

FARES = "https://www.easyjet.com/api/routepricing/v3/searchfares/GetLowestDailyFares"
HOMEPAGE = "https://www.easyjet.com/en/"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


SOF_LGW = load("lowest_daily_fares_SOF_LGW.json")


def homepage_html() -> str:
    next_data = {"props": {"pageProps": load("homepage_routes_en.json")}}
    return (
        "<html><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
        "</body></html>"
    )


@pytest.fixture
async def easyjet() -> AsyncIterator[EasyJetProvider]:
    async with httpx.AsyncClient() as client:
        yield EasyJetProvider(
            client, rate_limiter=RateLimiter(0), backoff_seconds=0, clock=lambda: NOW
        )


def test_satisfies_the_provider_interface() -> None:
    provider: FlightPriceProvider = EasyJetProvider(httpx.AsyncClient())
    assert provider.provider is Provider.EASYJET
    assert provider.lists_every_flight is False


# --- get_daily_fares -------------------------------------------------------------------


async def test_fetches_the_route_calendar(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(FARES).respond(json=SOF_LGW)

    legs = await easyjet.get_daily_fares(SOF, LGW, date(2026, 12, 1), date(2027, 5, 1))

    assert len(legs) == 101
    assert legs[0].price == Money(Decimal("122.99"), "EUR")
    assert legs[0].fetched_at == NOW
    assert route.call_count == 1
    assert dict(route.calls.last.request.url.params) == {
        "departureAirport": "SOF",
        "arrivalAirport": "LGW",
        "currency": "EUR",
    }


async def test_keeps_only_the_requested_dates(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(json=SOF_LGW)

    legs = await easyjet.get_daily_fares(SOF, LGW, date(2026, 12, 15), date(2026, 12, 21))

    assert legs
    assert all(date(2026, 12, 15) <= leg.departure.date() <= date(2026, 12, 21) for leg in legs)


async def test_fetches_again_on_every_call(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(FARES).respond(json=SOF_LGW)

    await easyjet.get_daily_fares(SOF, LGW, date(2026, 12, 1), date(2026, 12, 31))
    await easyjet.get_daily_fares(SOF, LGW, date(2027, 1, 1), date(2027, 1, 31))

    assert route.call_count == 2  # no memory in the provider (owner, 2026-12-10)


async def test_sends_the_requested_currency(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(FARES).respond(json=SOF_LGW)

    legs = await easyjet.get_daily_fares(
        SOF, LGW, date(2026, 12, 1), date(2026, 12, 31), currency="USD"
    )

    assert route.calls.last.request.url.params["currency"] == "USD"
    assert {leg.price.currency for leg in legs if leg.price} == {"USD"}


async def test_a_route_easyjet_does_not_fly_is_empty(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(json=[])

    assert await easyjet.get_daily_fares(VAR, LGW, date(2026, 12, 1), date(2026, 12, 31)) == []


async def test_rejects_a_backwards_range(easyjet: EasyJetProvider) -> None:
    with pytest.raises(ValueError, match="before"):
        await easyjet.get_daily_fares(SOF, LGW, date(2026, 12, 2), date(2026, 12, 1))


async def test_a_block_raises_throttled(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(403)

    with pytest.raises(ProviderThrottledError, match="Akamai"):
        await easyjet.get_daily_fares(SOF, LGW, date(2026, 12, 1), date(2026, 12, 31))


# --- get_flights_for_day ---------------------------------------------------------------


async def test_the_day_has_only_the_cheapest_flight(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(json=SOF_LGW)

    legs = await easyjet.get_flights_for_day(SOF, LGW, date(2026, 12, 15))

    assert len(legs) == 1
    assert legs[0].departure.date() == date(2026, 12, 15)
    assert legs[0].price_confidence is PriceConfidence.EXACT


async def test_a_day_without_flights_is_empty(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(json=SOF_LGW)

    assert await easyjet.get_flights_for_day(SOF, LGW, date(2027, 6, 1)) == []


# --- get_routes ------------------------------------------------------------------------


async def test_reads_routes_from_the_homepage_once(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(HOMEPAGE).respond(text=homepage_html())

    assert await easyjet.get_routes(SOF) == ["LGW", "MAN", "ORY"]
    assert await easyjet.get_routes(BOJ) == ["BER", "BRS", "LGW", "MAN"]
    assert route.call_count == 1
    assert route.calls.last.request.headers["Accept"] == "text/html"


async def test_routes_that_have_ended_are_left_out(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(HOMEPAGE).respond(text=homepage_html())
    later = datetime(2027, 2, 1, tzinfo=UTC)

    async with httpx.AsyncClient() as client:
        easyjet = EasyJetProvider(client, rate_limiter=RateLimiter(0), clock=lambda: later)
        assert await easyjet.get_routes(SOF) == ["LGW", "MAN"]  # SOF-ORY ended 2027-01-30


async def test_a_homepage_error_raises(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(HOMEPAGE).respond(404, text="Not found")

    with pytest.raises(ProviderRequestError, match="404"):
        await easyjet.get_routes(SOF)


async def test_a_changed_homepage_raises(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(HOMEPAGE).respond(text="<html>new design</html>")

    with pytest.raises(ProviderResponseError, match="__NEXT_DATA__"):
        await easyjet.get_routes(SOF)


# --- Fetch units for the cache ---------------------------------------------------------


def test_fetch_range_starts_today(easyjet: EasyJetProvider) -> None:
    assert easyjet.fetch_range(LookupKind.FARES, date(2027, 1, 10), date(2027, 1, 12)) == (
        date(2026, 12, 10),
        date(2027, 1, 12),
    )
    assert easyjet.quotes_requested_currency is True


async def test_fetch_covers_the_whole_schedule(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(FARES).respond(json=SOF_LGW)

    fetched = await easyjet.fetch(LookupKind.FARES, SOF, LGW, date(2026, 12, 10), date(2027, 1, 12))

    assert route.call_count == 1
    assert fetched.start == date(2026, 12, 10)
    assert fetched.end == date(2027, 4, 25)  # the schedule's last day
    assert fetched.fares == fetched.flights
    assert fetched.fares is not None
    assert all(leg.departure.date() >= date(2026, 12, 10) for leg in fetched.fares)


async def test_fetch_of_a_route_not_flown_covers_the_asked_range(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FARES).respond(json=[])

    fetched = await easyjet.fetch(LookupKind.FARES, VAR, LGW, date(2026, 12, 10), date(2027, 1, 12))

    assert (fetched.start, fetched.end, fetched.fares) == (
        date(2026, 12, 10),
        date(2027, 1, 12),
        [],
    )


async def test_lists_the_whole_route_network(
    easyjet: EasyJetProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(HOMEPAGE).respond(text=homepage_html())

    network = await easyjet.get_route_network()

    assert network["SOF"] == ["LGW", "MAN", "ORY"]
    assert network["BOJ"] == ["BER", "BRS", "LGW", "MAN"]
    assert not any(code.startswith("*") for code in network)
