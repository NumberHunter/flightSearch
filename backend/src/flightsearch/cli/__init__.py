"""The command line: `flightsearch search` runs a search, `flightsearch serve` the API."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Annotated

import typer
from pydantic import ValidationError

from flightsearch.bootstrap import load_reference_data, open_orchestrator
from flightsearch.cli.arguments import build_dates, parse_connection
from flightsearch.cli.output import format_result
from flightsearch.domain import SearchRequest
from flightsearch.domain.search_request import (
    DEFAULT_MAX_RESULTS,
    MAX_RESULTS_LIMIT,
    MAX_SUPPORTED_STOPS,
)
from flightsearch.logs import set_up_server_logging
from flightsearch.providers.http import utc_now
from flightsearch.reference import UnknownAirportError, UnknownGroupError
from flightsearch.search import AllAirlinesFailedError, SearchResult
from flightsearch.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)


@app.callback()
def main() -> None:
    """Find the cheapest low-cost trips within flexible dates."""


@app.command()
def search(
    origin: Annotated[
        str, typer.Argument(help="Where from: SOF, or VAR,SOF, or a group (BG), or VAR+150km.")
    ],
    destination: Annotated[str, typer.Argument(help="Where to, in the same form: LON.")],
    depart: Annotated[
        str | None,
        typer.Option(help="Departure day, or a range: 2027-01-01:2027-01-31."),
    ] = None,
    return_: Annotated[
        str | None, typer.Option("--return", help="Return day or range, like --depart.")
    ] = None,
    stay: Annotated[str | None, typer.Option(help="Nights at the destination: 3-7, or 5.")] = None,
    be_there: Annotated[
        str | None,
        typer.Option(help="Be there for this whole day, without flying on it. Needs --stay."),
    ] = None,
    same_airports: Annotated[
        bool, typer.Option("--same-airports", help="Return between the same two airports.")
    ] = False,
    stops: Annotated[
        int,
        typer.Option(min=0, max=MAX_SUPPORTED_STOPS, help="Most stops each way. 1 is slower."),
    ] = 0,
    connection: Annotated[
        str, typer.Option(help="Shortest and longest wait at a stop, in hours.")
    ] = "2-24",
    overnight: Annotated[
        bool, typer.Option(help="Allow waits between midnight and 05:00 at a stop.")
    ] = True,
    results: Annotated[
        int, typer.Option(min=1, max=MAX_RESULTS_LIMIT, help="How many trips to show.")
    ] = DEFAULT_MAX_RESULTS,
    links: Annotated[bool, typer.Option(help="Show booking links.")] = True,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Show timings and each failed lookup.")
    ] = False,
) -> None:
    """Search for trips, cheapest first. Without --return or --stay it's one-way."""
    _set_up_logging(verbose)
    settings = _load_settings()
    try:
        resolver = load_reference_data().resolver
        min_connection, max_layover = parse_connection(connection)
        request = SearchRequest(
            origin=resolver.parse(origin),
            destination=resolver.parse(destination),
            dates=build_dates(depart, return_, stay, be_there),
            max_stops=stops,
            min_connection=min_connection,
            max_layover=max_layover,
            allow_overnight_connections=overnight,
            allow_different_return_airport=not same_airports,
            max_results=results,
        )
        result = asyncio.run(_run(request, settings))
    except AllAirlinesFailedError as exc:
        raise _failure(str(exc), code=1) from exc
    except (ValueError, UnknownAirportError, UnknownGroupError) as exc:
        raise _failure(str(exc), code=2) from exc

    for warning in result.warnings:
        typer.echo(f"Warning: {warning}", err=True)
    typer.echo(format_result(result, now=utc_now(), links=links))


@app.command()
def serve(
    port: Annotated[int, typer.Option(min=1, max=65535, help="Which port to listen on.")] = 8000,
    host: Annotated[
        str,
        typer.Option(help="Which address to listen on. The API has no login: keep it private."),
    ] = "127.0.0.1",
) -> None:
    """Start the API, by default for this computer only. Try it at http://127.0.0.1:8000/docs."""
    settings = _load_settings()
    set_up_server_logging(settings.log_format)
    # Imported here so searches don't wait for the web framework to load.
    import uvicorn

    from flightsearch.api import create_app
    from flightsearch.feedback import open_feedback_box

    app = create_app(
        partial(open_orchestrator, settings),
        partial(open_feedback_box, settings.redis_url, settings.city_database),
    )
    # Our own logging instead of uvicorn's; the app logs the requests that fail.
    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)


def _load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        details = "; ".join(f"{error['loc'][0]}: {error['msg']}" for error in exc.errors())
        raise _failure(f"Invalid setting: {details}", code=2) from exc


async def _run(request: SearchRequest, settings: Settings) -> SearchResult:
    async with open_orchestrator(settings) as orchestrator:
        return await orchestrator.search(request)


def _failure(message: str, *, code: int) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(code)


# --- Logging ---------------------------------------------------------------------------


class _CacheDownOnce(logging.Filter):
    """One plain sentence when Redis is down, instead of a line from every airline."""

    def __init__(self) -> None:
        super().__init__()
        self._shown = False

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.getMessage().startswith("Cache unavailable"):
            return True
        if self._shown:
            return False
        self._shown = True
        record.msg = (
            "The price cache isn't running, so this search is slower. "
            "Start it with `docker compose up -d` in the infra folder."
        )
        record.args = ()
        return True


def _set_up_logging(verbose: bool) -> None:
    handler = logging.StreamHandler()
    if verbose:
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    else:
        handler.setFormatter(logging.Formatter("Warning: %(message)s"))
        handler.addFilter(_CacheDownOnce())
    logger = logging.getLogger("flightsearch")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO if verbose else logging.WARNING)
    logger.propagate = False
    # The result carries its own warning for each airline that failed.
    for name in ("flightsearch.search.orchestrator", "flightsearch.providers.http"):
        logging.getLogger(name).setLevel(logging.NOTSET if verbose else logging.ERROR)
