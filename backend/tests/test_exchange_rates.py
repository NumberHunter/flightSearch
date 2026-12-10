from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx

from flightsearch.domain import Money, UnknownCurrencyError
from flightsearch.reference import ExchangeRateError, fetch_ecb_rates, parse_ecb_daily
from flightsearch.reference.exchange_rates import AED_PER_USD, BAM_PER_EURO, ECB_DAILY_URL

DAILY = (Path(__file__).parent / "fixtures" / "ecb" / "eurofxref-daily.xml").read_bytes()


def ecb_xml(cubes: str) -> str:
    return (
        '<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
        'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
        f"<Cube>{cubes}</Cube></gesmes:Envelope>"
    )


def test_parses_the_daily_rates() -> None:
    rates = parse_ecb_daily(DAILY)

    assert rates.as_of == date(2026, 12, 4)
    assert rates.rate("USD") == Decimal("1.0801")
    assert rates.rate("GBP") == Decimal("0.83413")
    assert rates.rate("HUF") == Decimal("369.65")
    assert rates.rate("EUR") == 1


def test_converts_wizz_air_prices() -> None:
    rates = parse_ecb_daily(DAILY)

    assert rates.convert(Money(Decimal("108.99"), "GBP")) == Money(Decimal("130.66"), "EUR")


def test_adds_the_pegged_currencies() -> None:
    rates = parse_ecb_daily(DAILY)

    assert rates.rate("BAM") == BAM_PER_EURO
    assert rates.rate("AED") == Decimal("1.0801") * AED_PER_USD


def test_currencies_the_ecb_does_not_publish_are_unknown() -> None:
    rates = parse_ecb_daily(DAILY)

    with pytest.raises(UnknownCurrencyError):
        rates.convert(Money(Decimal("1000"), "RSD"))


def test_no_usd_means_no_aed() -> None:
    rates = parse_ecb_daily(
        ecb_xml('<Cube time="2026-12-04"><Cube currency="GBP" rate="0.8"/></Cube>')
    )

    assert "AED" not in rates.per_euro
    assert rates.rate("BAM") == BAM_PER_EURO


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        ("<not xml", "valid XML"),
        (ecb_xml('<Cube currency="GBP" rate="0.8"/>'), "dated"),
        (ecb_xml('<Cube time="yesterday"><Cube currency="GBP" rate="0.8"/></Cube>'), "date"),
        (ecb_xml('<Cube time="2026-12-04"><Cube currency="GBP" rate="lots"/></Cube>'), "GBP"),
        (ecb_xml('<Cube time="2026-12-04"><Cube currency="GBP" rate="-1"/></Cube>'), "invalid"),
        (ecb_xml('<Cube time="2026-12-04"></Cube>'), "no currencies"),
    ],
)
def test_bad_responses_raise(xml: str, message: str) -> None:
    with pytest.raises(ExchangeRateError, match=message):
        parse_ecb_daily(xml)


async def test_fetches_the_rates(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(ECB_DAILY_URL).respond(content=DAILY)

    async with httpx.AsyncClient() as client:
        rates = await fetch_ecb_rates(client)

    assert rates.as_of == date(2026, 12, 4)


async def test_fetch_creates_its_own_client(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(ECB_DAILY_URL).respond(content=DAILY)

    assert (await fetch_ecb_rates()).as_of == date(2026, 12, 4)


async def test_an_error_status_raises(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(ECB_DAILY_URL).respond(503)

    with pytest.raises(ExchangeRateError, match="503"):
        await fetch_ecb_rates()


async def test_a_network_error_raises(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(ECB_DAILY_URL).mock(side_effect=httpx.ConnectError("no route"))

    with pytest.raises(ExchangeRateError, match="Couldn't fetch"):
        await fetch_ecb_rates()
