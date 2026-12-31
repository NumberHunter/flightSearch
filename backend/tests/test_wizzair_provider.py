import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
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
from flightsearch.providers.wizzair import WizzAirProvider
from flightsearch.providers.wizzair.provider import DEFAULT_API_VERSION, date_windows
from flightsearch.reference import InMemoryAirportRepository

FIXTURES = Path(__file__).parent / "fixtures" / "wizzair"
AIRPORTS = InMemoryAirportRepository.load_default()
VAR, BGY, LTN, LGW, SOF, MAD = (
    AIRPORTS.get(code) for code in ("VAR", "BGY", "LTN", "LGW", "SOF", "MAD")
)
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

API = f"https://be.wizzair.com/{DEFAULT_API_VERSION}/Api/"
TIMETABLE = API + "search/timetableV2"
SMART_SEARCH = API + "search/SmartSearchCheapFlightsV2"
MAP = API + "asset/map"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


VAR_BGY = load("timetable_VAR_BGY_2027-02-01_2027-03-14.json")
SMART_FROM_VAR = load("smart_search_from_VAR.json")


def smart_search(origin: str, durations: dict[str, int]) -> dict[str, Any]:
    return {
        "items": [
            {
                "outboundFlight": {
                    "departureStation": origin,
                    "arrivalStation": destination,
                    "flightDurationMinutes": minutes,
                }
            }
            for destination, minutes in durations.items()
        ]
    }


def body(call: Any) -> Any:
    return json.loads(call.request.content)


@pytest.fixture
async def wizz() -> AsyncIterator[WizzAirProvider]:
    async with httpx.AsyncClient() as client:
        yield WizzAirProvider(
            client,
            rate_limiter=RateLimiter(0),
            backoff_seconds=0,
            clock=lambda: NOW,
            guess_interval=0,
        )


def test_satisfies_the_provider_interface() -> None:
    provider: FlightPriceProvider = WizzAirProvider(httpx.AsyncClient())
    assert provider.provider is Provider.WIZZAIR


# --- get_daily_fares -------------------------------------------------------------------


async def test_fetches_the_calendar_and_times_it(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    timetable = respx_mock.post(TIMETABLE).respond(json=VAR_BGY)
    smart = respx_mock.post(SMART_SEARCH).respond(json=SMART_FROM_VAR)

    legs = await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))

    assert len(legs) == 14
    assert legs[0].price == Money(Decimal("22.99"), "EUR")
    assert legs[0].arrival - legs[0].departure == timedelta(minutes=155)
    assert legs[0].fetched_at == NOW
    assert timetable.call_count == 1
    assert body(timetable.calls.last) == {
        "flightList": [
            {
                "departureStation": "VAR",
                "arrivalStation": "BGY",
                "from": "2027-02-01",
                "to": "2027-03-14",
            }
        ],
        "priceType": "regular",
        "adultCount": 1,
        "childCount": 0,
        "infantCount": 0,
    }
    assert smart.call_count == 1
    assert body(smart.calls.last)["departureStations"] == ["VAR"]


async def test_reuses_the_flight_durations(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(json=VAR_BGY)
    smart = respx_mock.post(SMART_SEARCH).respond(json=SMART_FROM_VAR)

    await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))
    await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))

    assert smart.call_count == 1


async def test_splits_long_ranges_into_42_day_requests(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    timetable = respx_mock.post(TIMETABLE).respond(json={"outboundFlights": []})

    legs = await wizz.get_daily_fares(VAR, BGY, date(2027, 1, 1), date(2027, 3, 31))

    assert legs == []
    windows = [
        (b["flightList"][0]["from"], b["flightList"][0]["to"]) for b in map(body, timetable.calls)
    ]
    assert windows == [
        ("2027-01-01", "2027-02-11"),
        ("2027-02-12", "2027-03-25"),
        ("2027-03-26", "2027-03-31"),
    ]


async def test_keeps_only_the_requested_dates(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(json=VAR_BGY)
    respx_mock.post(SMART_SEARCH).respond(json=SMART_FROM_VAR)

    legs = await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 4), date(2027, 2, 10))

    assert legs
    assert all(date(2027, 2, 4) <= leg.departure.date() <= date(2027, 2, 10) for leg in legs)


async def test_keeps_the_currency_and_ignores_the_requested_one(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(
        json=load("timetable_LTN_SOF_and_SOF_LTN_2026-12-07_2027-01-17.json")
    )
    respx_mock.post(SMART_SEARCH).respond(json=smart_search("LTN", {"SOF": 200}))

    legs = await wizz.get_daily_fares(
        LTN, SOF, date(2026, 12, 7), date(2027, 1, 17), currency="EUR"
    )

    assert {leg.price.currency for leg in legs if leg.price} == {"GBP"}


async def test_a_route_wizz_air_does_not_fly_is_empty(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(400, json=load("timetable_VAR_MAD_no_route.json"))
    smart = respx_mock.post(SMART_SEARCH).respond(json=SMART_FROM_VAR)

    assert await wizz.get_daily_fares(VAR, MAD, date(2027, 2, 1), date(2027, 3, 14)) == []
    assert smart.call_count == 0


async def test_a_substituted_airport_is_empty_without_looking_up_durations(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(json=load("timetable_VAR_LGW_substitutes_LTN.json"))
    smart = respx_mock.post(SMART_SEARCH).respond(json=SMART_FROM_VAR)

    assert await wizz.get_daily_fares(VAR, LGW, date(2027, 2, 1), date(2027, 3, 14)) == []
    assert smart.call_count == 0


async def test_other_validation_errors_raise(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(400, json=load("timetable_error_range_too_long.json"))

    with pytest.raises(ProviderRequestError, match="InvalidTimeDateRange"):
        await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))


async def test_an_outdated_api_version_says_so(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(url__regex="/search/timetableV2$").respond(404, text="<html>Not found</html>")

    with pytest.raises(ProviderResponseError, match="WIZZAIR_API_VERSION"):
        await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))


async def test_uses_the_configured_api_version(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post("https://be.wizzair.com/30.1.0/Api/search/timetableV2").respond(
        json={"outboundFlights": []}
    )
    async with httpx.AsyncClient() as client:
        wizz = WizzAirProvider(client, rate_limiter=RateLimiter(0), api_version="30.1.0")
        await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 2, 2))

    assert route.call_count == 1


async def test_a_block_raises_throttled(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(403)

    with pytest.raises(ProviderThrottledError, match="Wizz Air"):
        await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))


# --- missing flight durations ----------------------------------------------------------


async def test_a_missing_duration_is_refetched_once_then_skipped(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    respx_mock.post(TIMETABLE).respond(json=VAR_BGY)
    smart = respx_mock.post(SMART_SEARCH).respond(json=smart_search("VAR", {"LTN": 225}))

    with caplog.at_level(logging.WARNING):
        legs = await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))

    assert legs == []
    assert smart.call_count == 2
    assert "VAR-BGY" in caplog.text

    # No more refetches for the same route.
    assert await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14)) == []
    assert smart.call_count == 2


async def test_a_duration_found_on_the_refetch_is_used(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TIMETABLE).respond(json=VAR_BGY)
    smart = respx_mock.post(SMART_SEARCH).mock(
        side_effect=[
            httpx.Response(200, json=smart_search("VAR", {"LTN": 225})),
            httpx.Response(200, json=SMART_FROM_VAR),
        ]
    )

    legs = await wizz.get_daily_fares(VAR, BGY, date(2027, 2, 1), date(2027, 3, 14))

    assert len(legs) == 14
    assert smart.call_count == 2


# --- get_flights_for_day ---------------------------------------------------------------


async def test_lists_every_flight_of_the_day(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    timetable = respx_mock.post(TIMETABLE).respond(
        json=load("timetable_LTN_SOF_and_SOF_LTN_2026-12-07_2027-01-17.json")
    )
    respx_mock.post(SMART_SEARCH).respond(json=smart_search("LTN", {"SOF": 200}))

    legs = await wizz.get_flights_for_day(LTN, SOF, date(2026, 12, 7))

    assert [leg.departure.time().isoformat() for leg in legs] == ["08:15:00", "21:35:00"]
    assert [leg.price_confidence for leg in legs] == [
        PriceConfidence.EXACT,
        PriceConfidence.CHECK,
    ]
    flight = body(timetable.calls.last)["flightList"][0]
    assert (flight["from"], flight["to"]) == ("2026-12-07", "2026-12-07")


# --- get_routes ------------------------------------------------------------------------


async def test_fetches_the_route_map_once(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(MAP).respond(json=load("map.json"))

    assert len(await wizz.get_routes(VAR)) == 26
    assert len(await wizz.get_routes(SOF)) == 41
    assert route.call_count == 1
    assert route.calls.last.request.url.params["languageCode"] == "en-gb"


# --- date_windows ----------------------------------------------------------------------


def test_date_windows() -> None:
    assert date_windows(date(2027, 1, 1), date(2027, 1, 1), 42) == [
        (date(2027, 1, 1), date(2027, 1, 1))
    ]
    assert date_windows(date(2027, 1, 1), date(2027, 1, 5), 2) == [
        (date(2027, 1, 1), date(2027, 1, 2)),
        (date(2027, 1, 3), date(2027, 1, 4)),
        (date(2027, 1, 5), date(2027, 1, 5)),
    ]


def test_date_windows_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="before"):
        date_windows(date(2027, 1, 2), date(2027, 1, 1), 42)
    with pytest.raises(ValueError, match="max_days"):
        date_windows(date(2027, 1, 1), date(2027, 1, 2), 0)


# --- Fetch units for the cache ---------------------------------------------------------


def test_fetch_range_is_whole_42_day_windows() -> None:
    wizz = WizzAirProvider(httpx.AsyncClient())

    assert wizz.fetch_range(LookupKind.FARES, date(2027, 1, 10), date(2027, 1, 12)) == (
        date(2027, 1, 10),
        date(2027, 2, 20),
    )
    assert wizz.fetch_range(LookupKind.FLIGHTS, date(2027, 1, 1), date(2027, 2, 12)) == (
        date(2027, 1, 1),
        date(2027, 3, 25),
    )
    assert wizz.quotes_requested_currency is False


async def test_one_fetch_returns_fares_and_flights(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    timetable = respx_mock.post(TIMETABLE).respond(
        json=load("timetable_LTN_SOF_and_SOF_LTN_2026-12-07_2027-01-17.json")
    )
    respx_mock.post(SMART_SEARCH).respond(json=smart_search("LTN", {"SOF": 200}))

    fetched = await wizz.fetch(LookupKind.FARES, LTN, SOF, date(2026, 12, 7), date(2027, 1, 17))

    assert timetable.call_count == 1
    assert fetched.fares is not None
    assert fetched.flights is not None
    assert len(fetched.fares) == 41
    assert len(fetched.flights) > len(fetched.fares)


async def test_lists_the_whole_route_network(
    wizz: WizzAirProvider, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(MAP).respond(json=load("map.json"))

    network = await wizz.get_route_network()

    assert len(network["VAR"]) == 26
    assert len(network["SOF"]) == 41
    assert "MIL" not in network  # city groups aren't origins
    assert await wizz.get_routes(VAR) == network["VAR"]
