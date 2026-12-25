"""The orchestrator, with fake airlines: no network and no cache."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from search_helpers import AIRPORTS, BGY, MXP, SOF, STN, VAR, daily, leg, request

from flightsearch.domain import (
    Airport,
    AirportSpec,
    BeThereOn,
    DateWindow,
    ExactDates,
    ExchangeRates,
    FlexibleDates,
    GroupSpec,
    Leg,
    PriceConfidence,
    Provider,
    StayRange,
)
from flightsearch.providers import ProviderUnavailableError
from flightsearch.reference import (
    ExchangeRateError,
    InMemoryAirportGroupRepository,
    LocationOverlapError,
    LocationResolver,
)
from flightsearch.search import (
    AllAirlinesFailedError,
    NoPossibleDatesError,
    Orchestrator,
    PastDatesError,
    UnsupportedSearchError,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
RATES = ExchangeRates(date(2026, 12, 1), {"GBP": Decimal("0.80")})
RESOLVER = LocationResolver(AIRPORTS, InMemoryAirportGroupRepository.load_default(AIRPORTS))


def d(day: int) -> date:
    return date(2026, 12, day)


class FakeAirline:
    """Serves whatever legs it's given, and flies exactly the routes they use."""

    def __init__(
        self,
        legs: Sequence[Leg] = (),
        *,
        provider: Provider = Provider.RYANAIR,
        other_flights: Sequence[Leg] = (),
        lists_every_flight: bool = True,
        routes_fail: bool = False,
        fares_fail_from: Sequence[Airport] = (),
    ) -> None:
        self.legs = list(legs)
        self.provider = provider
        self.other_flights = list(other_flights)
        self.lists_every_flight = lists_every_flight
        self.routes_fail = routes_fail
        self.fares_fail_from = fares_fail_from
        self.fare_calls: list[tuple[str, str, date, date]] = []
        self.flight_calls: list[tuple[str, str, date]] = []

    async def get_routes(self, origin: Airport) -> list[str]:
        if self.routes_fail:
            raise ProviderUnavailableError(self.provider, "routes down")
        return sorted({leg.destination.iata for leg in self.legs if leg.origin == origin})

    async def get_daily_fares(
        self,
        origin: Airport,
        destination: Airport,
        date_from: date,
        date_to: date,
        currency: str = "EUR",
    ) -> list[Leg]:
        self.fare_calls.append((origin.iata, destination.iata, date_from, date_to))
        if origin in self.fares_fail_from:
            raise ProviderUnavailableError(self.provider, "fares down")
        return [
            leg
            for leg in self.legs
            if (leg.origin, leg.destination) == (origin, destination)
            and date_from <= leg.departure.date() <= date_to
        ]

    async def get_flights_for_day(
        self, origin: Airport, destination: Airport, day: date
    ) -> list[Leg]:
        self.flight_calls.append((origin.iata, destination.iata, day))
        return self.other_flights


def orchestrator(
    *airlines: FakeAirline, rates: ExchangeRates | None = RATES, now: datetime = NOW
) -> Orchestrator:
    async def load_rates() -> ExchangeRates:
        if rates is None:
            raise ExchangeRateError("ECB down")
        return rates

    return Orchestrator(airlines, RESOLVER, load_rates, clock=lambda: now)


ROUND_TRIP = FlexibleDates(DateWindow(d(5), d(7)), StayRange(3, 4))


# --- Finding trips ---------------------------------------------------------------------


async def test_combines_airlines_into_the_cheapest_round_trip() -> None:
    ryanair = FakeAirline(
        [
            leg(SOF, BGY, "2026-12-05 11:30", "2026-12-05 12:35", "10.00"),
            leg(BGY, SOF, "2026-12-08 13:00", "2026-12-08 16:10", "50.00"),
        ]
    )
    wizz = FakeAirline(
        [
            leg(SOF, BGY, "2026-12-05 08:00", "2026-12-05 09:05", "40.00"),
            leg(BGY, SOF, "2026-12-08 09:00", "2026-12-08 12:10", "15.00"),
        ],
        provider=Provider.WIZZAIR,
    )

    result = await orchestrator(ryanair, wizz).search(request(ROUND_TRIP))

    total = result.trips[0].total_price()
    assert total is not None and total.amount == Decimal("25.00")
    assert len(result.trips) == 4
    assert result.warnings == ()


async def test_only_asks_for_routes_the_airline_flies() -> None:
    airline = FakeAirline([*daily(SOF, BGY, d(5), d(7)), *daily(MXP, VAR, d(8), d(11))])

    result = await orchestrator(airline).search(
        request(
            ROUND_TRIP,
            origin=(AirportSpec("SOF"), AirportSpec("VAR")),
            destination=(GroupSpec("MIL"),),
        )
    )

    # The return may leave up to 4 nights after an arrival past midnight on the 8th.
    assert sorted(airline.fare_calls) == [
        ("MXP", "VAR", d(8), d(12)),
        ("SOF", "BGY", d(5), d(7)),
    ]
    assert {str(route) for route in result.routes} == {"SOF-BGY", "MXP-VAR"}


async def test_a_one_way_search_doesnt_look_up_returns() -> None:
    airline = FakeAirline([*daily(SOF, BGY, d(5), d(7)), *daily(BGY, SOF, d(5), d(7))])

    result = await orchestrator(airline).search(request(FlexibleDates(DateWindow(d(5), d(7)))))

    assert [str(route) for route in result.routes] == ["SOF-BGY"]
    assert len(result.trips) == 3


async def test_nobody_flying_the_route_is_not_a_failure() -> None:
    result = await orchestrator(FakeAirline(daily(SOF, STN, d(1), d(9)))).search(
        request(ExactDates(d(5)))
    )

    assert result.trips == ()
    assert result.routes == frozenset()
    assert result.warnings == ()


async def test_a_route_without_matching_flights_is_still_reported() -> None:
    result = await orchestrator(FakeAirline(daily(SOF, BGY, d(20), d(21)))).search(
        request(ExactDates(d(5)))
    )

    assert result.trips == ()
    assert [str(route) for route in result.routes] == ["SOF-BGY"]


async def test_airlines_are_checked_at_the_same_time() -> None:
    both_running = asyncio.Barrier(2)

    class Waiting(FakeAirline):
        async def get_routes(self, origin: Airport) -> list[str]:
            await both_running.wait()
            return await super().get_routes(origin)

    search = orchestrator(Waiting(), Waiting(provider=Provider.WIZZAIR)).search(
        request(ExactDates(d(5)))
    )
    await asyncio.wait_for(search, timeout=1)  # would hang if they ran one by one


# --- Failures --------------------------------------------------------------------------


async def test_one_airline_failing_keeps_the_others() -> None:
    result = await orchestrator(
        FakeAirline(daily(SOF, BGY, d(5), d(5))),
        FakeAirline(provider=Provider.WIZZAIR, routes_fail=True),
    ).search(request(ExactDates(d(5))))

    assert len(result.trips) == 1
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith("Wizz Air couldn't be checked")
    assert [report.failed for report in result.airlines] == [False, True]


async def test_some_failed_lookups_give_one_warning() -> None:
    airline = FakeAirline(
        [*daily(SOF, BGY, d(5), d(5)), *daily(VAR, BGY, d(5), d(5))], fares_fail_from=[VAR]
    )

    result = await orchestrator(airline).search(
        request(ExactDates(d(5)), origin=(AirportSpec("SOF"), AirportSpec("VAR")))
    )

    assert len(result.trips) == 1
    assert len(result.warnings) == 1
    assert "Ryanair: 1 of 4 lookups failed" in result.warnings[0]


@pytest.mark.parametrize(
    "airline",
    [
        FakeAirline(routes_fail=True),
        FakeAirline(daily(SOF, BGY, d(5), d(5)), fares_fail_from=[SOF]),
    ],
    ids=["no route list", "no fares"],
)
async def test_every_airline_failing_fails_the_search(airline: FakeAirline) -> None:
    with pytest.raises(AllAirlinesFailedError, match="Ryanair couldn't be checked"):
        await orchestrator(airline).search(request(ExactDates(d(5))))


# --- Be there on -----------------------------------------------------------------------

BE_THERE = BeThereOn(d(10), StayRange(2, 3))
TOO_LATE = leg(SOF, BGY, "2026-12-09 23:20", "2026-12-10 00:25", "5.00")
IN_TIME = leg(SOF, BGY, "2026-12-09 14:00", "2026-12-09 15:05", None)
RETURN = leg(BGY, SOF, "2026-12-11 13:00", "2026-12-11 16:10", "20.00")


async def test_be_there_on_looks_for_an_earlier_flight_the_day_before() -> None:
    airline = FakeAirline([TOO_LATE, RETURN], other_flights=[IN_TIME, TOO_LATE])

    result = await orchestrator(airline).search(request(BE_THERE))

    assert airline.flight_calls == [("SOF", "BGY", d(9))]
    assert [trip.outbound.legs[0] for trip in result.trips] == [IN_TIME]
    assert result.trips[0].price_confidence is PriceConfidence.CHECK


async def test_be_there_on_skips_the_extra_lookup_when_the_cheapest_works() -> None:
    airline = FakeAirline(
        [leg(SOF, BGY, "2026-12-09 11:30", "2026-12-09 12:35", "30.00"), RETURN],
        other_flights=[IN_TIME],
    )

    result = await orchestrator(airline).search(request(BE_THERE))

    assert airline.flight_calls == []
    assert len(result.trips) == 1


async def test_be_there_on_says_when_other_flights_cant_be_seen() -> None:
    airline = FakeAirline([TOO_LATE, RETURN], provider=Provider.EASYJET, lists_every_flight=False)

    result = await orchestrator(airline).search(request(BE_THERE))

    assert airline.flight_calls == []
    assert result.trips == ()
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith("easyJet SOF-BGY on 2026-12-09")


# --- Exchange rates --------------------------------------------------------------------


async def test_other_currencies_are_compared_in_euros() -> None:
    airline = FakeAirline(
        [
            leg(SOF, BGY, "2026-12-05 08:00", "2026-12-05 09:05", "20.00", currency="GBP"),
            leg(SOF, BGY, "2026-12-05 11:30", "2026-12-05 12:35", "24.00"),
        ]
    )

    result = await orchestrator(airline).search(request(ExactDates(d(5))))

    assert [trip.outbound.departure.hour for trip in result.trips] == [11, 8]  # 20 GBP = 25 EUR
    assert result.rates is RATES
    assert result.warnings == ()


@pytest.mark.parametrize(
    ("rates", "currency", "warning"),
    [
        (RATES, "RSD", "There's no exchange rate for some fares, so trips priced in RSD"),
        (None, "GBP", "Exchange rates couldn't be loaded, so trips priced in GBP"),
    ],
)
async def test_fares_without_a_rate_come_last_with_a_warning(
    rates: ExchangeRates | None, currency: str, warning: str
) -> None:
    airline = FakeAirline(
        [
            leg(SOF, BGY, "2026-12-05 08:00", "2026-12-05 09:05", "1.00", currency=currency),
            leg(SOF, BGY, "2026-12-05 11:30", "2026-12-05 12:35", "24.00"),
        ]
    )

    result = await orchestrator(airline, rates=rates).search(request(ExactDates(d(5))))

    assert [trip.outbound.departure.hour for trip in result.trips] == [11, 8]
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith(warning)


async def test_missing_rates_dont_matter_when_every_fare_is_in_euros() -> None:
    airline = FakeAirline(daily(SOF, BGY, d(5), d(5)))

    result = await orchestrator(airline, rates=None).search(request(ExactDates(d(5))))

    assert len(result.trips) == 1
    assert result.warnings == ()


# --- Dates and requests that can't be searched -----------------------------------------


async def test_past_days_and_departed_flights_are_skipped() -> None:
    airline = FakeAirline(daily(SOF, BGY, d(1), d(9)))  # 11:30 in Sofia
    now = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)  # 12:00 in Sofia

    result = await orchestrator(airline, now=now).search(
        request(FlexibleDates(DateWindow(d(3), d(8))))
    )

    assert airline.fare_calls == [("SOF", "BGY", d(6), d(8))]
    assert [trip.outbound.departure.day for trip in result.trips] == [7, 8]


async def test_today_is_the_departure_airports_local_date() -> None:
    airline = FakeAirline(daily(SOF, BGY, d(5), d(6)))
    now = datetime(2026, 12, 5, 22, 30, tzinfo=UTC)  # already 00:30 on the 6th in Sofia

    with pytest.raises(PastDatesError):
        await orchestrator(airline, now=now).search(request(ExactDates(d(5))))


@pytest.mark.parametrize(
    "dates", [ExactDates(date(2026, 11, 30)), BeThereOn(d(1), StayRange(2, 3))]
)
async def test_a_search_entirely_in_the_past_is_an_error(dates: ExactDates | BeThereOn) -> None:
    airline = FakeAirline()

    with pytest.raises(PastDatesError, match="2026-11-30"):
        await orchestrator(airline).search(request(dates))
    assert airline.fare_calls == []


async def test_stops_arent_supported_yet() -> None:
    with pytest.raises(UnsupportedSearchError, match="only direct flights"):
        await orchestrator(FakeAirline()).search(request(ExactDates(d(5)), max_stops=1))


async def test_impossible_requests_raise_before_any_lookup() -> None:
    airline = FakeAirline()
    search = orchestrator(airline).search

    with pytest.raises(LocationOverlapError):
        await search(request(ExactDates(d(5)), origin=(GroupSpec("MIL"),)))
    with pytest.raises(NoPossibleDatesError):
        await search(request(BeThereOn(d(20), StayRange(2, 3), depart=DateWindow(d(5), d(6)))))
    assert airline.fare_calls == []


def test_needs_at_least_one_airline() -> None:
    with pytest.raises(ValueError, match="at least one airline"):
        orchestrator()
