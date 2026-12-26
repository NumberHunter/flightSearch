"""The shared HTTP client. Retries and throttling are covered through the Ryanair tests;
these cover what only the other adapters use: POST and handing back other 4xx."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from flightsearch.domain import Provider
from flightsearch.providers import (
    ProviderRequestError,
    ProviderResponseError,
    ProviderThrottledError,
    ProviderUnavailableError,
    RateLimiter,
)
from flightsearch.providers.http import ProviderHttpClient

URL = "https://example.test/api"


@pytest.fixture
async def http() -> AsyncIterator[ProviderHttpClient]:
    async with httpx.AsyncClient() as client:
        yield ProviderHttpClient(
            Provider.WIZZAIR, client, rate_limiter=RateLimiter(0), backoff_seconds=0
        )


async def test_post_json_sends_the_body(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(URL).respond(json={"ok": True})

    assert await http.post_json(URL, {"a": [1]}) == {"ok": True}
    assert json.loads(route.calls.last.request.content) == {"a": [1]}


async def test_send_hands_back_other_client_errors(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.post(URL).respond(400, json={"validationCodes": ["X"]})

    response = await http.send("POST", URL, json={})

    assert response.status_code == 400
    assert route.call_count == 1  # not retried


async def test_decode_json_raises_on_an_error_status(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).respond(400)

    with pytest.raises(ProviderRequestError, match="400"):
        await http.get_json(URL)


async def test_decode_json_raises_on_a_body_that_is_not_json(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).respond(text="<html>")

    with pytest.raises(ProviderResponseError, match="JSON"):
        await http.get_json(URL)


async def test_stops_asking_an_airline_that_keeps_failing(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).respond(503)
    for _ in range(2):
        with pytest.raises(ProviderUnavailableError, match="503"):
            await http.get_json(URL)
    with pytest.raises(ProviderThrottledError, match="No requests will be sent for 60 s"):
        await http.get_json(URL)
    sent = route.call_count

    with pytest.raises(ProviderThrottledError, match="not sent"):
        await http.get_json(URL)
    assert route.call_count == sent


async def test_an_answer_resets_the_failure_count(
    http: ProviderHttpClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL)
    for _ in range(3):
        route.respond(503)
        with pytest.raises(ProviderUnavailableError):
            await http.get_json(URL)
        route.respond(json={})
        await http.get_json(URL)


def test_rejects_zero_attempts() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        ProviderHttpClient(Provider.WIZZAIR, rate_limiter=RateLimiter(0), max_attempts=0)
