"""HTTP plumbing shared by every airline adapter: rate limiting, retries and throttling.

None of the airlines publish a rate limit, so `ProviderHttpClient` reacts to what
the server says:
- Network errors and 5xx: retried with exponential backoff.
- HTTP 429 with a short `Retry-After`: every request is paused for that long, then
  this one is retried.
- HTTP 429 otherwise, or HTTP 403 (usually a block from the airline's CDN): the client
  stops sending anything for a cooldown period and raises `ProviderThrottledError`.
  Calls during the cooldown fail at once without a request, so a block isn't made worse.

Every other response, including other 4xx, is handed back to the adapter, because
some of them mean something specific to an airline (Wizz Air answers a route it
doesn't fly with HTTP 400 and a validation code).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from flightsearch.domain import Provider
from flightsearch.providers.base import (
    ProviderRequestError,
    ProviderResponseError,
    ProviderThrottledError,
    ProviderUnavailableError,
)
from flightsearch.providers.rate_limit import RateLimiter

DEFAULT_HEADERS = {"Accept": "application/json", "User-Agent": "flightsearch/0.1"}
DEFAULT_TIMEOUT = httpx.Timeout(15.0)
RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504})

# Throttling (see the module docstring). Seconds.
MAX_RETRY_AFTER_WAIT = 10.0  # a longer Retry-After means a cooldown, not a wait
THROTTLED_COOLDOWN = 60.0  # HTTP 429 without a usable Retry-After
BLOCKED_COOLDOWN = 300.0  # HTTP 403
# An airline that's down, or refusing us with server errors, isn't asked again for a while
# once this many requests in a row have failed, each after all its retries.
MAX_FAILURES_IN_A_ROW = 3
UNAVAILABLE_COOLDOWN = 60.0

logger = logging.getLogger(__name__)


class _TransientError(Exception):
    """A failure worth retrying: network trouble, a server error or a short HTTP 429."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def retry_after_seconds(value: str | None, now: datetime) -> float | None:
    """Seconds to wait from a `Retry-After` header: a number of seconds or an HTTP date.

    None if the header is missing or unreadable. A date in the past means 0.
    """
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # HTTP dates are always GMT
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - now).total_seconds())


def utc_now() -> datetime:
    return datetime.now(UTC)


class ProviderHttpClient:
    """One airline's HTTP traffic, with its own rate limit and cooldown state.

    Pass in an `httpx.AsyncClient` to share connections (or to test with a mock);
    otherwise this creates its own and closes it in `aclose()`.
    """

    def __init__(
        self,
        provider: Provider,
        client: httpx.AsyncClient | None = None,
        *,
        rate_limiter: RateLimiter,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        max_retry_after_wait: float = MAX_RETRY_AFTER_WAIT,
        clock: Callable[[], datetime] = utc_now,
        blocked_hint: str = "probably blocked by the airline's CDN",
    ) -> None:
        if max_attempts < 1:
            raise ValueError(f"max_attempts must be at least 1, got {max_attempts}")
        self.provider = provider
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=DEFAULT_TIMEOUT)
        self._rate_limiter = rate_limiter
        self._max_retry_after_wait = max_retry_after_wait
        self._blocked_hint = blocked_hint
        self._blocked_until: datetime | None = None
        self._failures_in_a_row = 0
        self._clock = clock
        self._retrying = AsyncRetrying(
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=backoff_seconds, max=30),
            retry=retry_if_exception_type(_TransientError),
            reraise=True,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> object:
        """GET, then decode the JSON body. Any error status raises."""
        return self.decode_json(await self.send("GET", url, params=params), url)

    async def post_json(self, url: str, body: object) -> object:
        """POST a JSON body, then decode the JSON response. Any error status raises."""
        return self.decode_json(await self.send("POST", url, json=body), url)

    async def send(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json: object = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send with rate limiting, retries and throttling.

        Returns every response that isn't a retryable failure, a 429 or a 403,
        including other 4xx: the caller decides what those mean.
        """
        try:
            response: httpx.Response = await self._retrying(
                self._send_once, method, url, params, json, headers
            )
        except _TransientError as exc:
            if exc.status_code == 429:  # still throttled after every short wait
                raise self._cool_down(THROTTLED_COOLDOWN, f"{url}: {exc}") from exc
            self._failures_in_a_row += 1
            if self._failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                self._failures_in_a_row = 0
                raise self._cool_down(UNAVAILABLE_COOLDOWN, f"{url}: {exc}") from exc
            raise ProviderUnavailableError(self.provider, f"{url}: {exc}") from exc
        self._failures_in_a_row = 0
        return response

    def decode_json(self, response: httpx.Response, url: str) -> object:
        if response.is_error:
            raise ProviderRequestError(self.provider, f"{url} returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderResponseError(self.provider, f"{url} didn't return JSON") from exc

    async def _send_once(
        self,
        method: str,
        url: str,
        params: Mapping[str, str] | None,
        json: Any,
        headers: Mapping[str, str] | None,
    ) -> httpx.Response:
        self._check_not_blocked(url)
        await self._rate_limiter.wait()  # every attempt counts, retries included
        self._check_not_blocked(url)  # a cooldown may have started while we waited
        try:
            response = await self.client.request(
                method, url, params=params, json=json, headers=headers
            )
        except httpx.TransportError as exc:
            raise _TransientError(f"{type(exc).__name__}: {exc}") from exc

        if response.status_code == 429:
            wait = retry_after_seconds(response.headers.get("Retry-After"), self._clock())
            if wait is not None and wait <= self._max_retry_after_wait:
                self._rate_limiter.pause(wait)  # holds back every request, not just this one
                raise _TransientError(
                    f"HTTP 429 Too Many Requests (Retry-After {wait:g} s)", status_code=429
                )
            raise self._cool_down(
                wait if wait is not None else THROTTLED_COOLDOWN,
                f"{url}: HTTP 429 Too Many Requests",
            )
        if response.status_code == 403:
            raise self._cool_down(
                BLOCKED_COOLDOWN, f"{url}: HTTP 403 Forbidden, {self._blocked_hint}"
            )
        if response.status_code in RETRYABLE_STATUS_CODES:
            raise _TransientError(f"HTTP {response.status_code}", status_code=response.status_code)
        return response

    def _check_not_blocked(self, url: str) -> None:
        if self._blocked_until is None:
            return
        remaining = (self._blocked_until - self._clock()).total_seconds()
        if remaining > 0:
            raise ProviderThrottledError(
                self.provider,
                f"{url}: not sent, still cooling down after the airline refused requests "
                f"({remaining:.0f} s left)",
                retry_after=remaining,
            )
        self._blocked_until = None

    def _cool_down(self, seconds: float, reason: str) -> ProviderThrottledError:
        """Stop sending requests for `seconds`; returns the error for the caller to raise."""
        self._blocked_until = self._clock() + timedelta(seconds=seconds)
        logger.warning("%s; pausing %s requests for %.0f s", reason, self.provider, seconds)
        return ProviderThrottledError(
            self.provider,
            f"{reason}. No requests will be sent for {seconds:.0f} s.",
            retry_after=seconds,
        )
