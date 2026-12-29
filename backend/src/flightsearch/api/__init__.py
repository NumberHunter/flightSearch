"""The HTTP API: `flightsearch serve`, then http://127.0.0.1:8000/docs to try it.

It has no login, and every search can send requests to the airlines, so never make it
public. When deployed, only the web page can reach it, and the page asks for the secret link
(`frontend/src/proxy.ts`).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from flightsearch.api.schemas import (
    ErrorOut,
    FeedbackIn,
    FeedbackOut,
    HealthOut,
    PlaceOut,
    RefreshOut,
    SearchIn,
    SearchOut,
    TripIn,
)
from flightsearch.bootstrap import load_reference_data
from flightsearch.feedback import FeedbackBox, FeedbackNotSavedError, TooMuchFeedbackError
from flightsearch.logs import current_search_id, fields, start_search_id
from flightsearch.reference import UnknownAirportError, UnknownGroupError
from flightsearch.search import (
    AllAirlinesFailedError,
    Orchestrator,
    RefreshFailedError,
    TooManySearchesError,
    describe_request,
)

logger = logging.getLogger(__name__)

_ERRORS: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorOut, "description": "The request can't be searched"},
    503: {
        "model": ErrorOut,
        "description": "The airlines couldn't be checked, or too many searches",
    },
}

_FEEDBACK_ERRORS: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorOut, "description": "The feedback is empty or too long"},
    429: {"model": ErrorOut, "description": "Too much feedback from one visitor"},
    503: {"model": ErrorOut, "description": "The feedback couldn't be saved"},
}


def _get_orchestrator(request: Request) -> Orchestrator:
    orchestrator: Orchestrator = request.app.state.orchestrator
    return orchestrator


def _get_feedback_box(request: Request) -> FeedbackBox:
    box: FeedbackBox = request.app.state.feedback_box
    return box


# At module level, because FastAPI looks route annotations up there.
Running = Annotated[Orchestrator, Depends(_get_orchestrator)]
Box = Annotated[FeedbackBox, Depends(_get_feedback_box)]


def create_app(
    open_orchestrator: Callable[[], AbstractAsyncContextManager[Orchestrator]],
    open_feedback_box: Callable[[], AbstractAsyncContextManager[FeedbackBox]],
) -> FastAPI:
    """The app. One orchestrator serves every request, so the airlines' rate limits hold
    however many searches run at once."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_orchestrator() as orchestrator, open_feedback_box() as feedback_box:
            app.state.orchestrator = orchestrator
            app.state.feedback_box = feedback_box
            yield

    app = FastAPI(title="flightSearch", lifespan=lifespan)
    reference = load_reference_data()

    @app.post("/searches", responses=_ERRORS)
    async def search(body: SearchIn, orchestrator: Running, http: Request) -> SearchOut:
        """The cheapest trips. Answers when every airline has been checked."""
        with _invalid_as_422():
            request = body.to_domain(reference.resolver)
            http.state.search = describe_request(request)  # for the log, if it fails
            result = await orchestrator.search(request)
        return SearchOut.of(result, current_search_id())

    @app.post("/trips/refresh", responses=_ERRORS)
    async def refresh(body: TripIn, orchestrator: Running) -> RefreshOut:
        """A trip's current prices, asked from the airlines again. Send the trip as a
        search returned it."""
        with _invalid_as_422():
            outbound = body.outbound.to_domain(reference.airports)
            inbound = None if body.inbound is None else body.inbound.to_domain(reference.airports)
            refreshed = await orchestrator.refresh(outbound, inbound)
        return RefreshOut.of(refreshed)

    @app.get("/places")
    async def places() -> list[PlaceOut]:
        """Every place a search can use, groups first. An airport whose code is also a
        group's (BER) is left out, because that code searches the group."""
        groups = sorted(reference.groups.all(), key=lambda group: group.name)
        codes = {group.code for group in groups}
        airports = sorted(reference.airports.all(), key=lambda airport: airport.iata)
        return [PlaceOut.group(group) for group in groups] + [
            PlaceOut.airport(airport) for airport in airports if airport.iata not in codes
        ]

    @app.post("/feedback", status_code=201, responses=_FEEDBACK_ERRORS)
    async def feedback(
        body: FeedbackIn, box: Box, x_real_ip: Annotated[str | None, Header()] = None
    ) -> FeedbackOut:
        """Saves a visitor's feedback for the owner. Railway sets X-Real-IP."""
        await box.save(body.message, name=body.name or None, ip=x_real_ip)
        return FeedbackOut()

    @app.get("/health")
    async def health() -> HealthOut:
        return HealthOut()

    _add_error_handlers(app)
    app.add_middleware(_SearchIds)
    return app


class _SearchIds:
    """Gives each search and refresh its ID before anything can go wrong with it. Each
    request runs in its own task, so the ID ends with the request."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in ("/searches", "/trips/refresh"):
            start_search_id()
        await self._app(scope, receive, send)


# --- Errors ----------------------------------------------------------------------------


@contextmanager
def _invalid_as_422() -> Iterator[None]:
    """The domain explains invalid requests with ValueErrors and unknown-place errors."""
    try:
        yield
    except (ValueError, UnknownAirportError, UnknownGroupError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def refused(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        """Searches that can't be run, and addresses that don't exist."""
        return _error(request, exc.status_code, str(exc.detail), headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, exc: RequestValidationError) -> JSONResponse:
        """The same shape as every other error, instead of FastAPI's list."""
        problems = [
            f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}"
            for error in exc.errors()
        ]
        return _error(request, 422, "; ".join(problems))

    @app.exception_handler(AllAirlinesFailedError)
    @app.exception_handler(RefreshFailedError)
    @app.exception_handler(TooManySearchesError)
    @app.exception_handler(FeedbackNotSavedError)
    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        return _error(request, 503, str(exc))

    @app.exception_handler(TooMuchFeedbackError)
    async def too_much(request: Request, exc: Exception) -> JSONResponse:
        return _error(request, 429, str(exc))

    @app.exception_handler(Exception)
    async def bug(request: Request, exc: Exception) -> JSONResponse:
        """The server logs the traceback itself."""
        return _error(request, 500, "Something went wrong on our side. Try again in a minute.")


def _error(
    request: Request, status: int, detail: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """The only record of a request that failed: successful ones log what they did."""
    search = getattr(request.state, "search", None)
    logger.log(
        logging.ERROR if status >= 500 else logging.WARNING,
        "%s %s failed (%d): %s%s",
        request.method,
        request.url.path,
        status,
        detail,
        f" (search: {search})" if search else "",
        extra=fields(event="failure", path=request.url.path, status=status),
    )
    body = ErrorOut(detail=detail, search_id=current_search_id())
    return JSONResponse(body.model_dump(exclude_none=True), status_code=status, headers=headers)
