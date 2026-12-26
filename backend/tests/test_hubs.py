"""Choosing the airports to connect at."""

from search_helpers import AIRPORTS, BGY, SOF, STN, VAR

from flightsearch.search import choose_hubs

DTM = AIRPORTS.get("DTM")
VIE = AIRPORTS.get("VIE")
BTS = AIRPORTS.get("BTS")
DUB = AIRPORTS.get("DUB")


def test_a_hub_needs_flights_to_both_ends() -> None:
    assert choose_hubs([(VAR, VIE), (VAR, BTS)], [(BGY, BTS), (BGY, DTM)]) == [BTS]


def test_airports_far_out_of_the_way_are_left_out() -> None:
    # Dortmund adds 58% to Varna-Bergamo, and Dublin well over 100%.
    links = [(VAR, DTM), (VAR, DUB)], [(BGY, DTM), (BGY, DUB)]
    assert choose_hubs(*links) == [DTM]
    assert choose_hubs(*links, max_detour=1.5) == []


def test_keeps_the_best_connected_then_the_shortest_detour() -> None:
    origins = [(VAR, VIE), (VAR, BTS), (VAR, DTM), (VAR, DTM)]  # two airlines fly to DTM
    destinations = [(BGY, VIE), (BGY, BTS), (BGY, DTM)]
    ranked = choose_hubs(origins, destinations)
    assert ranked[0] == DTM
    assert set(ranked[1:]) == {VIE, BTS}
    assert choose_hubs(origins, destinations, max_hubs=1) == [DTM]


def test_either_end_is_never_a_hub() -> None:
    assert choose_hubs([(VAR, SOF), (SOF, STN), (VAR, STN)], [(BGY, SOF), (STN, SOF)]) == []
