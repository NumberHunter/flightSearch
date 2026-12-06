"""Airport groups: named sets of airports, like MIL = BGY + LIN + MXP.

`AirportGroupRepository` is the interface; `InMemoryAirportGroupRepository` loads the
committed `data/airport_groups.csv`, one row per group: `code,name,airports`, with the
airports separated by spaces. Every airport must exist in the airport repository, so
a typo fails at startup, not in the middle of a search.

Membership rule (owner, 2026-12-06): the IATA city code's airports plus the secondary
airports low-cost airlines sell under that city's name, even distant ones.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Iterator
from importlib import resources
from pathlib import Path
from typing import Protocol

from flightsearch.domain import AirportGroup
from flightsearch.reference.airports import (
    AirportDataError,
    AirportRepository,
    UnknownAirportError,
)


class UnknownGroupError(KeyError):
    """Raised when a group code is not in the reference data."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def __str__(self) -> str:
        return f"Unknown airport group: {self.code!r}"


class AirportGroupRepository(Protocol):
    def get(self, code: str) -> AirportGroup:
        """Return the group for a code (case-insensitive).

        Raises UnknownGroupError if the code is not known.
        """
        ...

    def find(self, code: str) -> AirportGroup | None:
        """Like `get`, but returns None for unknown codes."""
        ...

    def all(self) -> list[AirportGroup]:
        """Every group, sorted by code."""
        ...


class InMemoryAirportGroupRepository:
    def __init__(self, groups: Iterable[AirportGroup]) -> None:
        by_code: dict[str, AirportGroup] = {}
        for group in groups:
            if group.code in by_code:
                raise AirportDataError(f"Duplicate airport group code: {group.code}")
            by_code[group.code] = group
        self._by_code = dict(sorted(by_code.items()))

    @classmethod
    def from_csv(cls, path: Path, airports: AirportRepository) -> InMemoryAirportGroupRepository:
        with path.open(encoding="utf-8", newline="") as f:
            return cls(_parse_rows(csv.DictReader(f), airports, source=str(path)))

    @classmethod
    def load_default(cls, airports: AirportRepository) -> InMemoryAirportGroupRepository:
        """Load the group file shipped inside the package."""
        data = resources.files("flightsearch").joinpath("data", "airport_groups.csv")
        with resources.as_file(data) as path:
            return cls.from_csv(path, airports)

    def get(self, code: str) -> AirportGroup:
        group = self.find(code)
        if group is None:
            raise UnknownGroupError(code)
        return group

    def find(self, code: str) -> AirportGroup | None:
        return self._by_code.get(code.strip().upper())

    def all(self) -> list[AirportGroup]:
        return list(self._by_code.values())


def _parse_rows(
    rows: Iterable[dict[str, str | None]], airports: AirportRepository, source: str
) -> Iterator[AirportGroup]:
    # Line 1 is the header, so data starts on line 2.
    for line, row in enumerate(rows, start=2):
        code, name, members = row.get("code"), row.get("name"), row.get("airports")
        if code is None or name is None or members is None:
            raise AirportDataError(f"{source}, line {line}: needs code, name and airports")
        try:
            yield AirportGroup(
                code=code,
                name=name,
                airports=frozenset(airports.get(iata) for iata in members.split()),
            )
        except (UnknownAirportError, ValueError) as exc:
            raise AirportDataError(f"{source}, line {line}: {exc}") from exc
