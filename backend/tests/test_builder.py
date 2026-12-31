from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from search_helpers import BGY, MXP, SOF, STN, VAR, daily, leg, request

from flightsearch.domain import (
    BeThereOn,
    DateWindow,
    ExactDates,
    ExchangeRates,
    FlexibleDates,
    Leg,
    Money,
    PriceConfidence,
    StayRange,
    Trip,
)
from flightsearch.search import build_trips, build_trips_and_calendar

SOFIA = frozenset({SOF})
MILAN = frozenset({BGY, MXP})
BULGARIA = frozenset({SOF, VAR})


def d(day: int) -> date:
    return date(2026, 12, day)


def price(trip: Trip) -> Decimal:
    total = trip.total_price()
    assert total is not None
    return total.amount


# --- Flexible dates --------------------------------------------------------------------


def test_cheapest_round_trips_within_the_stay() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-02 11:30", "2026-12-02 12:35", "30.00"),
        leg(SOF, BGY, "2026-12-03 11:30", "2026-12-03 12:35", "15.00"),
        leg(BGY, SOF, "2026-12-05 13:00", "2026-12-05 16:10", "40.00"),  # 2 nights: too short
        leg(BGY, SOF, "2026-12-07 13:00", "2026-12-07 16:10", "25.00"),
        leg(BGY, SOF, "2026-12-09 13:00", "2026-12-09 16:10", "10.00"),
    ]
    dates = FlexibleDates(DateWindow(d(1), d(5)), StayRange(3, 6))

    trips = build_trips(legs, origins=SOFIA, destinations=MILAN, request=request(dates))

    # 3rd -> 5th is 2 nights and 2nd -> 9th is 7: both outside the stay.
    assert [(trip.outbound.departure.day, trip.nights, price(trip)) for trip in trips] == [
        (3, 6, Decimal("25.00")),
        (3, 4, Decimal("40.00")),
        (2, 5, Decimal("55.00")),
        (2, 3, Decimal("70.00")),
    ]


def test_one_way_trips() -> None:
    legs = daily(SOF, BGY, d(1), d(10))
    legs[4] = leg(SOF, BGY, "2026-12-05 11:30", "2026-12-05 12:35", "9.99")

    trips = build_trips(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(FlexibleDates(DateWindow(d(3), d(7)))),
    )

    assert len(trips) == 5
    assert all(trip.inbound is None for trip in trips)
    assert trips[0].outbound.departure.date() == d(5)


def test_ties_go_to_the_earlier_departure() -> None:
    trips = build_trips(
        daily(SOF, BGY, d(1), d(10)),
        origins=SOFIA,
        destinations=MILAN,
        request=request(FlexibleDates(DateWindow(d(3), d(7)))),
    )
    assert [trip.outbound.departure.day for trip in trips] == [3, 4, 5, 6, 7]


def test_keeps_only_max_results() -> None:
    trips = build_trips(
        [*daily(SOF, BGY, d(1), d(20)), *daily(BGY, SOF, d(1), d(31))],
        origins=SOFIA,
        destinations=MILAN,
        request=request(FlexibleDates(DateWindow(d(1), d(20)), StayRange(1, 10)), max_results=7),
    )
    assert len(trips) == 7


# --- Exact dates -----------------------------------------------------------------------


def test_exact_dates_use_only_those_days() -> None:
    legs = [*daily(SOF, BGY, d(1), d(20)), *daily(BGY, SOF, d(1), d(20))]

    trips = build_trips(
        legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10), d(15)))
    )

    assert len(trips) == 1
    assert trips[0].outbound.departure.date() == d(10)
    assert trips[0].inbound is not None
    assert trips[0].inbound.departure.date() == d(15)


# --- Be there on -----------------------------------------------------------------------


def test_be_there_on_skips_an_arrival_on_the_target_date() -> None:
    legs = [
        # Cheapest, but lands at 00:25 on the 15th: you'd fly on the target date.
        leg(SOF, BGY, "2026-12-14 23:20", "2026-12-15 00:25", "5.00"),
        leg(SOF, BGY, "2026-12-14 13:35", "2026-12-14 14:40", "30.00"),
        leg(BGY, SOF, "2026-12-15 19:00", "2026-12-15 22:10", "5.00"),  # leaves on the target
        leg(BGY, SOF, "2026-12-16 13:00", "2026-12-16 16:10", "20.00"),
    ]

    trips = build_trips(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(BeThereOn(d(15), StayRange(2, 4))),
    )

    assert len(trips) == 1
    assert price(trips[0]) == Decimal("50.00")
    assert trips[0].nights == 2


def test_be_there_on_respects_the_stay_range() -> None:
    legs = [*daily(SOF, BGY, d(1), d(14)), *daily(BGY, SOF, d(16), d(31))]

    trips = build_trips(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(BeThereOn(d(15), StayRange(3, 4)), max_results=100),
    )

    # Arrive 12th-14th, leave 16th or later, 3-4 nights.
    assert sorted((trip.outbound.departure.day, trip.nights) for trip in trips) == [
        (12, 4),
        (13, 3),
        (13, 4),
        (14, 3),
        (14, 4),
    ]


# --- Airports --------------------------------------------------------------------------


@pytest.mark.parametrize("allowed", [True, False])
def test_different_return_airport_at_the_origin(allowed: bool) -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "20.00"),
        leg(BGY, VAR, "2026-12-15 13:00", "2026-12-15 16:10", "5.00"),
        leg(BGY, SOF, "2026-12-15 13:00", "2026-12-15 16:10", "50.00"),
    ]
    trips = build_trips(
        legs,
        origins=BULGARIA,
        destinations=MILAN,
        request=request(ExactDates(d(10), d(15)), allow_different_return_airport=allowed),
    )
    assert trips[0].inbound is not None
    assert trips[0].inbound.destination == (VAR if allowed else SOF)
    assert len(trips) == (2 if allowed else 1)


@pytest.mark.parametrize("allowed", [True, False])
def test_different_return_airport_at_the_destination(allowed: bool) -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "20.00"),
        leg(MXP, SOF, "2026-12-15 13:00", "2026-12-15 16:10", "5.00"),
        leg(BGY, SOF, "2026-12-15 13:00", "2026-12-15 16:10", "50.00"),
    ]
    trips = build_trips(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(10), d(15)), allow_different_return_airport=allowed),
    )
    assert trips[0].inbound is not None
    assert trips[0].inbound.origin == (MXP if allowed else BGY)


def test_ignores_legs_between_other_airports() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35"),
        leg(VAR, BGY, "2026-12-10 09:00", "2026-12-10 10:05", "1.00"),  # VAR not an origin
        leg(SOF, STN, "2026-12-10 08:00", "2026-12-10 10:00", "1.00"),
    ]
    trips = build_trips(legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10))))
    assert [trip.outbound.origin for trip in trips] == [SOF]
    assert trips[0].outbound.destination == BGY


def test_rejects_overlapping_location_sets() -> None:
    with pytest.raises(ValueError, match="SOF"):
        build_trips([], origins=BULGARIA, destinations=SOFIA, request=request(ExactDates(d(10))))


def test_no_legs_means_no_trips() -> None:
    assert (
        build_trips([], origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10)))) == []
    )


# --- One stop --------------------------------------------------------------------------


def one_stop_legs(second_departs: str) -> list[Leg]:
    return [
        leg(SOF, STN, "2026-12-10 08:00", "2026-12-10 10:00", "10.00"),
        leg(STN, BGY, f"2026-12-10 {second_departs}", "2026-12-10 23:00", "10.00"),
    ]


@pytest.mark.parametrize(
    ("second_departs", "found"),
    [("11:00", False), ("12:00", True), ("20:00", True)],  # lands 10:00, 2 h minimum
)
def test_one_stop_needs_the_minimum_connection(second_departs: str, found: bool) -> None:
    trips = build_trips(
        one_stop_legs(second_departs),
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(10)), max_stops=1),
    )
    assert bool(trips) is found
    if found:
        assert trips[0].outbound.stops == 1
        assert trips[0].outbound.layovers[0] >= timedelta(hours=2)


def test_one_stop_respects_the_maximum_layover() -> None:
    trips = build_trips(
        one_stop_legs("20:00"),
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(10)), max_stops=1, max_layover=timedelta(hours=6)),
    )
    assert trips == []


@pytest.mark.parametrize(
    ("departs", "lands", "leaves", "overnight"),
    [
        ("2026-12-10 17:00", "2026-12-10 20:00", "2026-12-10 23:30", False),
        ("2026-12-10 17:00", "2026-12-10 21:30", "2026-12-11 09:00", True),
        ("2026-12-10 01:00", "2026-12-10 04:30", "2026-12-10 07:00", True),
        ("2026-12-10 01:00", "2026-12-10 05:00", "2026-12-10 08:00", False),
    ],
)
def test_overnight_connections_can_be_left_out(
    departs: str, lands: str, leaves: str, overnight: bool
) -> None:
    legs = [
        leg(SOF, STN, departs, lands),
        leg(STN, BGY, leaves, f"{datetime.fromisoformat(leaves) + timedelta(hours=3)}"),
    ]

    def search(allowed: bool) -> list[Trip]:
        return build_trips(
            legs,
            origins=SOFIA,
            destinations=MILAN,
            request=request(
                ExactDates(d(10)),
                max_stops=1,
                allow_overnight_connections=allowed,
            ),
        )

    [trip] = search(allowed=True)
    assert trip.outbound.connections[0].is_overnight is overnight
    assert len(search(allowed=False)) == (0 if overnight else 1)


def test_no_connections_when_max_stops_is_zero() -> None:
    trips = build_trips(
        one_stop_legs("12:00"),
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(10))),
    )
    assert trips == []


def test_a_destination_airport_is_not_a_hub() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 08:00", "2026-12-10 09:05", "10.00"),
        leg(BGY, MXP, "2026-12-10 12:00", "2026-12-10 13:00", "10.00"),
    ]
    trips = build_trips(
        legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10)), max_stops=1)
    )
    assert [trip.outbound.stops for trip in trips] == [0]


# --- Ranking ---------------------------------------------------------------------------


def test_check_price_trips_rank_after_priced_ones() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 08:00", "2026-12-10 09:05", None),  # price unknown
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "90.00"),
        leg(
            SOF,
            BGY,
            "2026-12-10 18:00",
            "2026-12-10 19:05",
            "5.00",
            confidence=PriceConfidence.CHECK,
        ),
    ]
    trips = build_trips(legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10))))
    assert [trip.price_confidence for trip in trips] == [
        PriceConfidence.EXACT,
        PriceConfidence.CHECK,
        PriceConfidence.CHECK,
    ]
    # Check-price trips by their known partial price: the unknown one counts as 0.
    assert [trip.outbound.departure.hour for trip in trips] == [11, 8, 18]


RATES = ExchangeRates(date(2026, 12, 1), {"RON": Decimal("5.00")})


def test_prices_in_other_currencies_are_compared_in_euros() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 08:00", "2026-12-10 09:05", "60.00", currency="RON"),  # 12 EUR
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "15.00"),
    ]
    trips = build_trips(
        legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10))), rates=RATES
    )
    assert [trip.total_price(RATES) for trip in trips] == [
        Money(Decimal("60.00"), "RON"),
        Money(Decimal("15.00"), "EUR"),
    ]


@pytest.mark.parametrize("rates", [RATES, None])
def test_prices_without_a_rate_rank_between_priced_and_check_price(
    rates: ExchangeRates | None,
) -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 06:00", "2026-12-10 07:05", None),
        leg(SOF, BGY, "2026-12-10 08:00", "2026-12-10 09:05", "900.00", currency="RSD"),
        leg(SOF, BGY, "2026-12-10 09:00", "2026-12-10 10:05", "600.00", currency="RSD"),
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "99.00"),
    ]
    trips = build_trips(
        legs, origins=SOFIA, destinations=MILAN, request=request(ExactDates(d(10))), rates=rates
    )
    # EUR, then the two RSD fares cheapest first, then the unknown price.
    assert [trip.outbound.departure.hour for trip in trips] == [11, 9, 8, 6]


def test_a_return_without_a_rate_keeps_the_trip() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-10 11:30", "2026-12-10 12:35", "15.00"),
        leg(BGY, SOF, "2026-12-13 08:00", "2026-12-13 11:05", "10.00", currency="RSD"),
        leg(BGY, SOF, "2026-12-13 13:00", "2026-12-13 16:05", "200.00"),
    ]
    trips = build_trips(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(10), d(13))),
        rates=RATES,
    )
    returns = [trip.inbound.departure.hour for trip in trips if trip.inbound is not None]
    assert returns == [13, 8]


# --- The price calendar ----------------------------------------------------------------


def test_the_calendar_covers_trips_that_miss_the_list() -> None:
    legs = daily(SOF, BGY, d(1), d(3)) + daily(BGY, SOF, d(4), d(5), price="15.00")
    dates = FlexibleDates(DateWindow(d(1), d(3)), StayRange(2, 3))

    trips, calendar = build_trips_and_calendar(
        legs, origins=SOFIA, destinations=MILAN, request=request(dates, max_results=1)
    )

    assert len(trips) == 1
    assert [(cell.day, cell.nights) for cell in calendar] == [
        (d(1), 3),
        (d(2), 2),
        (d(2), 3),
        (d(3), 2),
    ]
    assert all(price(cell.trips[0]) == Decimal("35.00") for cell in calendar)


def test_a_calendar_cell_keeps_its_five_cheapest() -> None:
    prices = ["70", "10", "60", "20", "50", "30", "40"] * 4  # enough to be trimmed on the way
    legs = [
        leg(SOF, BGY, f"2026-12-02 11:{minute:02}", "2026-12-02 12:35", amount)
        for minute, amount in enumerate(prices)
    ]

    _, [cell] = build_trips_and_calendar(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(FlexibleDates(DateWindow(d(1), d(5)))),
    )

    assert (cell.day, cell.nights) == (d(2), None)
    assert [price(trip) for trip in cell.trips] == [
        Decimal(amount) for amount in (10, 10, 10, 10, 20)
    ]


def test_the_calendar_leaves_out_prices_it_cannot_compare() -> None:
    legs = [
        leg(SOF, BGY, "2026-12-01 11:30", "2026-12-01 12:35", None),
        leg(SOF, BGY, "2026-12-02 11:30", "2026-12-02 12:35", "900", currency="RSD"),
    ]

    trips, calendar = build_trips_and_calendar(
        legs,
        origins=SOFIA,
        destinations=MILAN,
        request=request(FlexibleDates(DateWindow(d(1), d(5)))),
    )

    assert len(trips) == 2
    assert calendar == []


def test_only_flexible_dates_have_a_calendar() -> None:
    _, calendar = build_trips_and_calendar(
        daily(SOF, BGY, d(1), d(1)),
        origins=SOFIA,
        destinations=MILAN,
        request=request(ExactDates(d(1))),
    )

    assert calendar == []
