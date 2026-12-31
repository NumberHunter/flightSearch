"""The JSON the API takes and returns, and its translation to and from the domain.

Amounts are strings ("25.99"), so no precision is lost on the way to the page. Flight
times are local to each airport, with their UTC offset.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from flightsearch.domain import (
    AIRLINE_NAMES,
    Airport,
    AirportGroup,
    BeThereOn,
    Connection,
    DateWindow,
    ExactDates,
    ExchangeRates,
    FlexibleDates,
    Journey,
    Leg,
    Money,
    PriceConfidence,
    Provider,
    SearchRequest,
    StayRange,
    Trip,
)
from flightsearch.domain.search_request import (
    DEFAULT_MAX_LAYOVER,
    DEFAULT_MAX_RESULTS,
    DEFAULT_MIN_CONNECTION,
    MAX_RESULTS_LIMIT,
    MAX_SUPPORTED_STOPS,
)
from flightsearch.reference import AirportRepository, LocationResolver
from flightsearch.search import (
    AirlineReport,
    CalendarCell,
    FlightRef,
    RefreshedTrip,
    SearchResult,
    TripTotal,
    trip_total,
)

# Airlines sell about a year ahead. A mistyped year shouldn't send hundreds of requests.
MAX_WINDOW_DAYS = 366
MAX_NIGHTS = 365

_HOUR = timedelta(hours=1)

# --- Requests --------------------------------------------------------------------------


class _In(BaseModel):
    """Unknown fields are errors, so a typo isn't silently ignored."""

    model_config = ConfigDict(extra="forbid")


class WindowIn(_In):
    """A range of dates, including both ends."""

    start: date
    end: date

    def to_domain(self) -> DateWindow:
        window = DateWindow(self.start, self.end)
        if window.length > MAX_WINDOW_DAYS:
            raise ValueError(f"A range of dates can be at most {MAX_WINDOW_DAYS} days")
        return window


class StayIn(_In):
    """Nights at the destination."""

    min_nights: Annotated[int, Field(ge=0, le=MAX_NIGHTS)]
    max_nights: Annotated[int, Field(ge=0, le=MAX_NIGHTS)]

    def to_domain(self) -> StayRange:
        return StayRange(self.min_nights, self.max_nights)


class ExactDatesIn(_In):
    type: Literal["exact"]
    depart: date
    return_: Annotated[date | None, Field(alias="return")] = None

    def to_domain(self) -> ExactDates:
        return ExactDates(self.depart, self.return_)


class FlexibleDatesIn(_In):
    """One-way if both `stay` and `return` are left out."""

    type: Literal["flexible"]
    depart: WindowIn
    stay: StayIn | None = None
    return_: Annotated[WindowIn | None, Field(alias="return")] = None

    def to_domain(self) -> FlexibleDates:
        return FlexibleDates(
            self.depart.to_domain(),
            self.stay.to_domain() if self.stay is not None else None,
            self.return_.to_domain() if self.return_ is not None else None,
        )


class BeThereOnIn(_In):
    """At the destination for the whole of `date`, without flying that day."""

    type: Literal["be_there_on"]
    date: date
    stay: StayIn
    depart: WindowIn | None = None

    def to_domain(self) -> BeThereOn:
        return BeThereOn(
            self.date,
            self.stay.to_domain(),
            self.depart.to_domain() if self.depart is not None else None,
        )


class ConnectionIn(_In):
    """Which waits between two flights to allow. Overnight means any time between
    midnight and 05:00."""

    min_hours: Annotated[float, Field(ge=0, le=100)] = DEFAULT_MIN_CONNECTION / _HOUR
    max_hours: Annotated[float, Field(ge=0, le=100)] = DEFAULT_MAX_LAYOVER / _HOUR
    overnight: bool = True


class SearchIn(_In):
    """Places are airport codes (SOF), group codes (LON) or distances (VAR+150km)."""

    origin: Annotated[list[str], Field(min_length=1, examples=[["VAR", "SOF"]])]
    destination: Annotated[list[str], Field(min_length=1, examples=[["LON"]])]
    dates: Annotated[ExactDatesIn | FlexibleDatesIn | BeThereOnIn, Field(discriminator="type")]
    same_airports: bool = False
    max_stops: Annotated[int, Field(ge=0, le=MAX_SUPPORTED_STOPS)] = 0
    connection: ConnectionIn = ConnectionIn()
    max_results: Annotated[int, Field(ge=1, le=MAX_RESULTS_LIMIT)] = DEFAULT_MAX_RESULTS

    def to_domain(self, resolver: LocationResolver) -> SearchRequest:
        return SearchRequest(
            origin=resolver.parse(",".join(self.origin)),
            destination=resolver.parse(",".join(self.destination)),
            dates=self.dates.to_domain(),
            allow_different_return_airport=not self.same_airports,
            max_stops=self.max_stops,
            min_connection=timedelta(hours=self.connection.min_hours),
            max_layover=timedelta(hours=self.connection.max_hours),
            allow_overnight_connections=self.connection.overnight,
            max_results=self.max_results,
        )


class FlightIn(BaseModel):
    """Which flight to refresh. Other fields are ignored, so the page can send back a
    trip exactly as it received it."""

    provider: Provider
    origin: str
    destination: str
    departure: AwareDatetime
    arrival: AwareDatetime

    def to_domain(self, airports: AirportRepository) -> FlightRef:
        origin, destination = airports.get(self.origin), airports.get(self.destination)
        return FlightRef(
            provider=self.provider,
            origin=origin,
            destination=destination,
            departure=self.departure.astimezone(origin.timezone),
            arrival=self.arrival.astimezone(destination.timezone),
        )


class JourneyIn(BaseModel):
    legs: Annotated[list[FlightIn], Field(min_length=1, max_length=2)]

    def to_domain(self, airports: AirportRepository) -> list[FlightRef]:
        return [leg.to_domain(airports) for leg in self.legs]


class TripIn(BaseModel):
    outbound: JourneyIn
    inbound: JourneyIn | None = None


# --- Responses -------------------------------------------------------------------------


class MoneyOut(BaseModel):
    amount: str
    currency: str

    @classmethod
    def of(cls, money: Money) -> Self:
        return cls(amount=str(money.amount), currency=money.currency)


class TotalOut(BaseModel):
    """Show `euros`, plus each of `unconverted`, plus "check price" if it's set."""

    euros: MoneyOut | None
    unconverted: list[MoneyOut]
    is_estimate: bool
    check_price: bool

    @classmethod
    def of(cls, total: TripTotal) -> Self:
        return cls(
            euros=None if total.euros is None else MoneyOut.of(total.euros),
            unconverted=[MoneyOut.of(money) for money in total.unconverted],
            is_estimate=total.is_estimate,
            check_price=total.check_price,
        )


class LegOut(BaseModel):
    provider: Provider
    airline_name: str
    flight_number: str | None
    origin: str
    destination: str
    departure: AwareDatetime
    arrival: AwareDatetime
    duration_minutes: int
    price: MoneyOut | None
    price_confidence: PriceConfidence
    booking_url: str | None
    fetched_at: AwareDatetime

    @classmethod
    def of(cls, leg: Leg) -> Self:
        return cls(
            provider=leg.provider,
            airline_name=AIRLINE_NAMES[leg.provider],
            flight_number=leg.flight_number,
            origin=leg.origin.iata,
            destination=leg.destination.iata,
            departure=leg.departure,
            arrival=leg.arrival,
            duration_minutes=_minutes(leg.duration),
            price=None if leg.price is None else MoneyOut.of(leg.price),
            price_confidence=leg.price_confidence,
            booking_url=leg.booking_url,
            fetched_at=leg.fetched_at,
        )


class ConnectionOut(BaseModel):
    airport: str
    duration_minutes: int
    overnight: bool

    @classmethod
    def of(cls, connection: Connection) -> Self:
        return cls(
            airport=connection.airport.iata,
            duration_minutes=_minutes(connection.duration),
            overnight=connection.is_overnight,
        )


class JourneyOut(BaseModel):
    """`connections` are the waits between legs. Each leg is a separate ticket."""

    legs: list[LegOut]
    connections: list[ConnectionOut]
    duration_minutes: int
    stops: int

    @classmethod
    def of(cls, journey: Journey) -> Self:
        return cls(
            legs=[LegOut.of(leg) for leg in journey.legs],
            connections=[ConnectionOut.of(stop) for stop in journey.connections],
            duration_minutes=_minutes(journey.duration),
            stops=journey.stops,
        )


class TripOut(BaseModel):
    outbound: JourneyOut
    inbound: JourneyOut | None
    nights: int | None
    total: TotalOut

    @classmethod
    def of(cls, trip: Trip, rates: ExchangeRates | None) -> Self:
        return cls(
            outbound=JourneyOut.of(trip.outbound),
            inbound=None if trip.inbound is None else JourneyOut.of(trip.inbound),
            nights=trip.nights,
            total=TotalOut.of(trip_total(trip, rates)),
        )


class CalendarTripOut(BaseModel):
    """`outbound` and `inbound` are positions in the calendar's lists of journeys."""

    outbound: int
    inbound: int | None
    euros: str
    is_estimate: bool


class CalendarCellOut(BaseModel):
    """The cheapest trips for one departure day and number of nights, cheapest first."""

    day: date
    nights: int | None
    trips: list[CalendarTripOut]


class CalendarOut(BaseModel):
    """Each journey is listed once, because many trips share it."""

    outbound: list[JourneyOut]
    inbound: list[JourneyOut]
    cells: list[CalendarCellOut]

    @classmethod
    def of(cls, cells: Sequence[CalendarCell], rates: ExchangeRates | None) -> Self:
        outbound, inbound = _JourneyList(), _JourneyList()

        def trip_out(trip: Trip) -> CalendarTripOut:
            total = trip_total(trip, rates)
            assert total.euros is not None  # the calendar only has trips priced in euros
            return CalendarTripOut(
                outbound=outbound.position(trip.outbound),
                inbound=None if trip.inbound is None else inbound.position(trip.inbound),
                euros=str(total.euros.amount),
                is_estimate=total.is_estimate,
            )

        cells_out = [
            CalendarCellOut(day=cell.day, nights=cell.nights, trips=[*map(trip_out, cell.trips)])
            for cell in cells
        ]
        return cls(outbound=outbound.journeys, inbound=inbound.journeys, cells=cells_out)


class _JourneyList:
    """Journeys in the order they're first used. The builder reuses the same objects."""

    def __init__(self) -> None:
        self.journeys: list[JourneyOut] = []
        self._positions: dict[int, int] = {}

    def position(self, journey: Journey) -> int:
        if id(journey) not in self._positions:
            self._positions[id(journey)] = len(self.journeys)
            self.journeys.append(JourneyOut.of(journey))
        return self._positions[id(journey)]


class RouteOut(BaseModel):
    origin: str
    destination: str


class AirlineOut(BaseModel):
    provider: Provider
    name: str
    routes: list[RouteOut]
    failed: bool
    seconds: float

    @classmethod
    def of(cls, report: AirlineReport) -> Self:
        return cls(
            provider=report.provider,
            name=AIRLINE_NAMES[report.provider],
            routes=[
                RouteOut(origin=route.origin.iata, destination=route.destination.iata)
                for route in report.routes
            ],
            failed=report.failed,
            seconds=round(report.seconds, 3),
        )


class SearchOut(BaseModel):
    """`airlines` explains an empty result: no routes means nobody flies there direct.
    `connection_airports` are where stops were tried. `search_id` finds it in the log.
    `calendar` is null if the dates aren't flexible or there's nothing to show in it."""

    trips: list[TripOut]
    calendar: CalendarOut | None
    warnings: list[str]
    airlines: list[AirlineOut]
    connection_airports: list[str]
    seconds: float
    search_id: str | None

    @classmethod
    def of(cls, result: SearchResult, search_id: str | None = None) -> Self:
        return cls(
            trips=[TripOut.of(trip, result.rates) for trip in result.trips],
            calendar=CalendarOut.of(result.calendar, result.rates) if result.calendar else None,
            warnings=list(result.warnings),
            airlines=[AirlineOut.of(report) for report in result.airlines],
            connection_airports=[hub.iata for hub in result.hubs],
            seconds=round(result.seconds, 3),
            search_id=search_id,
        )


class RefreshOut(BaseModel):
    trip: TripOut
    warnings: list[str]

    @classmethod
    def of(cls, refreshed: RefreshedTrip) -> Self:
        return cls(
            trip=TripOut.of(refreshed.trip, refreshed.rates), warnings=list(refreshed.warnings)
        )


class PlaceOut(BaseModel):
    """`code` is what a search takes. `airports` lists a group's airports."""

    code: str
    name: str
    type: Literal["airport", "group"]
    city: str | None = None
    country_code: str | None = None
    airports: list[str] = []

    @classmethod
    def airport(cls, airport: Airport) -> Self:
        return cls(
            code=airport.iata,
            name=airport.name,
            type="airport",
            city=airport.city,
            country_code=airport.country_code,
        )

    @classmethod
    def group(cls, group: AirportGroup) -> Self:
        return cls(
            code=group.code,
            name=group.name,
            type="group",
            airports=sorted(airport.iata for airport in group.airports),
        )


class FeedbackIn(_In):
    model_config = ConfigDict(str_strip_whitespace=True)

    message: Annotated[str, Field(min_length=1, max_length=2000)]
    name: Annotated[str, Field(max_length=100)] | None = None


class FeedbackOut(BaseModel):
    status: Literal["saved"] = "saved"


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"


class ErrorOut(BaseModel):
    """Every error has one sentence to show to the user. `search_id` finds a failed search
    or refresh in the log."""

    detail: str
    search_id: str | None = None


def _minutes(duration: timedelta) -> int:
    return int(duration.total_seconds() // 60)
