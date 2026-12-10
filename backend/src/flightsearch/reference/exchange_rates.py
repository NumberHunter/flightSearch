"""Exchange rates from the European Central Bank's daily reference rates.

Wizz Air prices every flight in its departure airport's currency (London Luton in GBP,
Budapest in HUF), so ranking trips needs rates to compare them in EUR. The ECB
publishes one set of rates per working day, around 16:00 CET, for about 30
currencies, free and without a key:
https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml

Some currencies Wizz Air uses aren't published by the ECB. Two of them have official
fixed pegs, so their rates are derived exactly:
- BAM (Bosnia and Herzegovina): 1.95583 per euro, by law.
- AED (United Arab Emirates): 3.6725 per US dollar, so it follows the ECB's USD rate.
Others (ALL, GEL, MDL, MKD, RSD) are left out; converting them raises
`UnknownCurrencyError`.

These are reference rates for comparing prices. The amount actually charged depends
on the card's rate at booking time.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

import httpx

from flightsearch.domain import ExchangeRates

ECB_DAILY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_ECB_NAMESPACE = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"

BAM_PER_EURO = Decimal("1.95583")
AED_PER_USD = Decimal("3.6725")


class ExchangeRateError(Exception):
    """The rates couldn't be fetched, or the response wasn't in the expected shape."""


def parse_ecb_daily(xml: str | bytes) -> ExchangeRates:
    """Parse the ECB's `eurofxref-daily.xml`, adding the pegged currencies."""
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ExchangeRateError(f"ECB rates aren't valid XML: {exc}") from exc

    day_cube = next(
        (cube for cube in root.iter(f"{_ECB_NAMESPACE}Cube") if "time" in cube.attrib), None
    )
    if day_cube is None:
        raise ExchangeRateError("ECB rates have no dated <Cube time=...> element")
    try:
        as_of = date.fromisoformat(day_cube.attrib["time"])
    except ValueError as exc:
        raise ExchangeRateError(f"ECB rates have an invalid date: {exc}") from exc

    per_euro: dict[str, Decimal] = {}
    for cube in day_cube.iter(f"{_ECB_NAMESPACE}Cube"):
        currency, rate = cube.attrib.get("currency"), cube.attrib.get("rate")
        if currency is None:
            continue  # the dated Cube itself
        try:
            per_euro[currency] = Decimal(rate or "")
        except InvalidOperation as exc:
            raise ExchangeRateError(f"ECB rate for {currency} isn't a number: {rate!r}") from exc
    if not per_euro:
        raise ExchangeRateError("ECB rates list no currencies")

    per_euro.setdefault("BAM", BAM_PER_EURO)
    if "USD" in per_euro:
        per_euro.setdefault("AED", per_euro["USD"] * AED_PER_USD)

    try:
        return ExchangeRates(as_of=as_of, per_euro=per_euro)
    except ValueError as exc:
        raise ExchangeRateError(f"ECB rates are invalid: {exc}") from exc


async def fetch_ecb_rates(client: httpx.AsyncClient | None = None) -> ExchangeRates:
    """Download and parse today's ECB reference rates.

    Rates change once per working day, so callers should cache the result for hours,
    not fetch it per search.
    """
    owns_client = client is None
    client = client or httpx.AsyncClient(
        headers={"User-Agent": "flightsearch/0.1"}, timeout=httpx.Timeout(15.0)
    )
    try:
        response = await client.get(ECB_DAILY_URL)
    except httpx.HTTPError as exc:
        raise ExchangeRateError(f"Couldn't fetch ECB rates: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()
    if response.is_error:
        raise ExchangeRateError(f"ECB rates returned HTTP {response.status_code}")
    return parse_ecb_daily(response.content)
