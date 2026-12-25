from datetime import date
from pathlib import Path

import pytest

from flightsearch.domain import (
    Airport,
    AirportGroup,
    AirportSpec,
    ExactDates,
    GroupSpec,
    LocationSpec,
    RadiusSpec,
    SearchRequest,
)
from flightsearch.reference import (
    AirportDataError,
    InMemoryAirportGroupRepository,
    InMemoryAirportRepository,
    LocationOverlapError,
    LocationResolver,
    UnknownAirportError,
    UnknownGroupError,
)

AIRPORTS = InMemoryAirportRepository.load_default()
GROUPS = InMemoryAirportGroupRepository.load_default(AIRPORTS)
RESOLVER = LocationResolver(AIRPORTS, GROUPS)


def codes(airports: frozenset[Airport]) -> set[str]:
    return {airport.iata for airport in airports}


# --- AirportGroup ----------------------------------------------------------------------


def test_group_holds_its_airports() -> None:
    group = AirportGroup("MIL", "Milan", frozenset({AIRPORTS.get("BGY"), AIRPORTS.get("MXP")}))
    assert codes(group.airports) == {"BGY", "MXP"}


@pytest.mark.parametrize(
    ("code", "name", "airports", "message"),
    [
        ("mil", "Milan", {"BGY"}, "upper-case"),
        ("", "Milan", {"BGY"}, "letters or digits"),
        ("MI L", "Milan", {"BGY"}, "letters or digits"),
        ("MIL", " ", {"BGY"}, "needs a name"),
        ("MIL", "Milan", set(), "at least one airport"),
    ],
)
def test_group_validation(code: str, name: str, airports: set[str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AirportGroup(code, name, frozenset(AIRPORTS.get(iata) for iata in airports))


# --- The shipped groups file -----------------------------------------------------------


def test_shipped_groups_load() -> None:
    assert len(GROUPS.all()) == 22
    assert [group.code for group in GROUPS.all()] == sorted(group.code for group in GROUPS.all())


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("BG", {"SOF", "VAR", "BOJ", "PDV"}),
        ("MIL", {"BGY", "LIN", "MXP"}),
        ("PAR", {"CDG", "ORY", "BVA"}),  # Beauvais: sold as "Paris" by low-cost airlines
        ("LON", {"LCY", "LGW", "LHR", "LTN", "SEN", "STN"}),
    ],
)
def test_shipped_group_members(code: str, expected: set[str]) -> None:
    assert codes(GROUPS.get(code).airports) == expected


def test_group_lookup_is_case_insensitive() -> None:
    assert GROUPS.get(" mil ").code == "MIL"


def test_unknown_group() -> None:
    assert GROUPS.find("XYZ") is None
    with pytest.raises(UnknownGroupError, match="Unknown airport group: 'XYZ'"):
        GROUPS.get("XYZ")


# --- Loading errors --------------------------------------------------------------------


def write_groups(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "groups.csv"
    path.write_text("code,name,airports\n" + body, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("MIL,Milan,BGY XXX\n", "line 2.*Unknown airport: 'XXX'"),
        ("MIL,Milan\n", "line 2.*needs code, name and airports"),
        ("MIL,Milan,\n", "line 2.*at least one airport"),
        ("MIL,Milan,BGY\nMIL,Milano,MXP\n", "Duplicate airport group code: MIL"),
    ],
)
def test_malformed_groups_file(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(AirportDataError, match=message):
        InMemoryAirportGroupRepository.from_csv(write_groups(tmp_path, body), AIRPORTS)


# --- LocationResolver ------------------------------------------------------------------


def test_resolves_a_single_airport() -> None:
    assert codes(RESOLVER.resolve([AirportSpec("VAR")])) == {"VAR"}


def test_resolves_a_group() -> None:
    assert codes(RESOLVER.resolve([GroupSpec("MIL")])) == {"BGY", "LIN", "MXP"}


@pytest.mark.parametrize(
    ("km", "expected"),
    [
        (50, {"VAR"}),  # the centre is always included
        (100, {"VAR", "BOJ"}),  # Burgas is 78 km away
        (150, {"VAR", "BOJ", "CND"}),  # Constanța, Romania, is 136 km away
    ],
)
def test_resolves_a_radius(km: float, expected: set[str]) -> None:
    assert codes(RESOLVER.resolve([RadiusSpec("VAR", km)])) == expected


def test_merges_several_specs() -> None:
    airports = RESOLVER.resolve([RadiusSpec("VAR", 100), AirportSpec("SOF"), GroupSpec("BG")])
    assert codes(airports) == {"VAR", "BOJ", "SOF", "PDV"}


@pytest.mark.parametrize(
    ("spec", "error"),
    [
        (AirportSpec("XXX"), UnknownAirportError),
        (GroupSpec("XYZ"), UnknownGroupError),
        (RadiusSpec("XXX", 100), UnknownAirportError),
    ],
)
def test_unknown_codes(spec: LocationSpec, error: type[Exception]) -> None:
    with pytest.raises(error):
        RESOLVER.resolve([spec])


def request(
    origin: tuple[LocationSpec, ...], destination: tuple[LocationSpec, ...]
) -> SearchRequest:
    return SearchRequest(
        origin=origin, destination=destination, dates=ExactDates(date(2026, 12, 10))
    )


def test_resolves_both_sides_of_a_request() -> None:
    resolved = RESOLVER.resolve_request(
        request((AirportSpec("VAR"), AirportSpec("SOF")), (GroupSpec("MIL"),))
    )
    assert codes(resolved.origins) == {"VAR", "SOF"}
    assert codes(resolved.destinations) == {"BGY", "LIN", "MXP"}


def test_rejects_overlapping_sides() -> None:
    # Plovdiv is 137 km from Sofia, so it's in both sets.
    with pytest.raises(LocationOverlapError, match="PDV") as caught:
        RESOLVER.resolve_request(request((RadiusSpec("SOF", 150),), (GroupSpec("BG"),)))
    assert "SOF" in codes(caught.value.shared)


# --- Places as text --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "specs"),
    [
        ("sof", (AirportSpec("SOF"),)),
        ("VAR, SOF", (AirportSpec("VAR"), AirportSpec("SOF"))),
        ("LON", (GroupSpec("LON"),)),
        ("BG", (GroupSpec("BG"),)),
        ("BER", (GroupSpec("BER"),)),  # also an airport: the group wins
        ("VAR+150km", (RadiusSpec("VAR", 150),)),
        ("var+99.5,SOF", (RadiusSpec("VAR", 99.5), AirportSpec("SOF"))),
    ],
)
def test_parses_places(text: str, specs: tuple[LocationSpec, ...]) -> None:
    assert RESOLVER.parse(text) == specs


@pytest.mark.parametrize("text", ["", "SOF,", "Sofia", "VAR+", "VAR+150mi", "V1R"])
def test_rejects_text_that_isnt_a_place(text: str) -> None:
    with pytest.raises(ValueError, match="isn't a place"):
        RESOLVER.parse(text)


@pytest.mark.parametrize("text", ["XXX", "XXX+100km"])
def test_rejects_unknown_codes(text: str) -> None:
    with pytest.raises(UnknownAirportError, match="XXX"):
        RESOLVER.parse(text)
