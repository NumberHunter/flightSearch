"""The HTTP API: `flightsearch serve`, then http://127.0.0.1:8000/docs to try it.

It has no login, and every search can send requests to the airlines, so never make it
public. When deployed, only the web page can reach it, and the page asks for the secret link
(`frontend/src/proxy.ts`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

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
from flightsearch.reference import UnknownAirportError, UnknownGroupError
from flightsearch.search import (
    AllAirlinesFailedError,
    Orchestrator,
    RefreshFailedError,
    TooManySearchesError,
)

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
    async def search(body: SearchIn, orchestrator: Running) -> SearchOut:
        """The cheapest trips. Answers when every airline has been checked."""
        with _invalid_as_422():
            request = body.to_domain(reference.resolver)
            result = await orchestrator.search(request)
        return SearchOut.of(result)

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
    return app


# --- Errors ----------------------------------------------------------------------------


@contextmanager
def _invalid_as_422() -> Iterator[None]:
    """The domain explains invalid requests with ValueErrors and unknown-place errors."""
    try:
        yield
    except (ValueError, UnknownAirportError, UnknownGroupError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, exc: RequestValidationError) -> JSONResponse:
        """The same shape as every other error, instead of FastAPI's list."""
        problems = [
            f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}"
            for error in exc.errors()
        ]
        return JSONResponse({"detail": "; ".join(problems)}, status_code=422)

    @app.exception_handler(AllAirlinesFailedError)
    @app.exception_handler(RefreshFailedError)
    @app.exception_handler(TooManySearchesError)
    @app.exception_handler(FeedbackNotSavedError)
    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(TooMuchFeedbackError)
    async def too_much(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429)
