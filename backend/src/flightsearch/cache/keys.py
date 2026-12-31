"""Cache keys, in one place so the queue workers can reuse them later.

Flight data has one key per route per day (owner, 2026-12-11):
`v1:fares:ryanair:SOF:STN:EUR:2027-01-21`. The `v1` changes if the stored format does,
so old entries are simply never read again.

`unit_key` names one fetch unit. Within a process it makes concurrent lookups share a
fetch; later it becomes the queue's job ID, so duplicate lookups are merged.
"""

from __future__ import annotations

from datetime import date

from flightsearch.domain import Airport, Provider
from flightsearch.providers.base import LookupKind

VERSION = "v1"
# In place of a currency code, for providers that ignore the requested currency (Wizz Air).
NATIVE_CURRENCY = "native"
RATES_KEY = f"{VERSION}:rates:ecb"
WIZZAIR_VERSION_KEY = f"{VERSION}:api-version:wizzair"


def lookup_key(
    kind: LookupKind,
    provider: Provider,
    origin: Airport,
    destination: Airport,
    currency: str,
    day: date,
) -> str:
    return (
        f"{VERSION}:{kind}:{provider}:{origin.iata}:{destination.iata}:{currency}:{day.isoformat()}"
    )


def unit_key(
    kind: LookupKind,
    provider: Provider,
    origin: Airport,
    destination: Airport,
    currency: str,
    start: date,
    end: date,
) -> str:
    return (
        f"{VERSION}:unit:{kind}:{provider}:{origin.iata}:{destination.iata}:{currency}:"
        f"{start.isoformat()}:{end.isoformat()}"
    )


def routes_key(provider: Provider, origin: Airport) -> str:
    return f"{VERSION}:routes:{provider}:{origin.iata}"


def network_key(provider: Provider) -> str:
    return f"{VERSION}:network:{provider}"
