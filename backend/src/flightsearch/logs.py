"""What the server logs, and how (owner, 2026-12-29).

Every line about a search or a price refresh carries its search ID, which the page shows
when something goes wrong. Never log IP addresses, visitors' names or feedback text.

On a server each line is JSON, so a host like Railway can filter by level or by a field
such as `search_id`. Locally it's plain text. A line's fields come from
`logger.info(..., extra=fields(trips=30))`; the plain text leaves them out, so the message
has to make sense without them.
"""

from __future__ import annotations

import json
import logging
import secrets
import sys
from collections import Counter
from contextvars import ContextVar
from typing import Any, Literal

from flightsearch.domain import Provider

LogFormat = Literal["text", "json"]

# Without letters and digits that are easy to mix up, since people read these out.
_ID_CHARACTERS = "abcdefghjkmnpqrstuvwxyz23456789"
_FIELDS = "fields"
_JSON_LEVELS = {"WARNING": "warn", "CRITICAL": "error"}  # the names Railway uses

# Tasks inherit these, so everything a search starts logs under its ID and counts for it.
_search_id: ContextVar[str | None] = ContextVar("search_id", default=None)
_saved_lookups: ContextVar[Counter[Provider] | None] = ContextVar("saved_lookups", default=None)


def start_search_id() -> str:
    """Give the current task, and every task it starts, a new search ID."""
    search_id = "".join(secrets.choice(_ID_CHARACTERS) for _ in range(6))
    _search_id.set(search_id)
    return search_id


def current_search_id() -> str | None:
    return _search_id.get()


def count_saved_lookups() -> Counter[Provider]:
    """Start counting this search's lookups that needed no request to the airline."""
    counter: Counter[Provider] = Counter()
    _saved_lookups.set(counter)
    return counter


def note_saved_lookup(provider: Provider) -> None:
    """Called by the price cache. Does nothing when nobody is counting."""
    counter = _saved_lookups.get()
    if counter is not None:
        counter[provider] += 1


def fields(**values: Any) -> dict[str, Any]:
    """For a logging call's `extra`: values to filter by, next to the message."""
    return {_FIELDS: values}


class TextFormatter(logging.Formatter):
    """`14:05:09 INFO [k7f2mx] Search finished: ...`"""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")

    def formatMessage(self, record: logging.LogRecord) -> str:
        record.message = _with_id(record.message)
        return super().formatMessage(record)


class JsonFormatter(logging.Formatter):
    """One JSON object per line, in the shape Railway reads."""

    def format(self, record: logging.LogRecord) -> str:
        message = _with_id(record.getMessage())
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        entry = {
            **getattr(record, _FIELDS, {}),
            "level": _JSON_LEVELS.get(record.levelname, record.levelname.lower()),
            "message": message,
            "logger": record.name,
        }
        if (search_id := current_search_id()) is not None:
            entry["search_id"] = search_id
        return json.dumps(entry, ensure_ascii=False, default=str)


def _with_id(message: str) -> str:
    search_id = current_search_id()
    return message if search_id is None else f"[{search_id}] {message}"


def set_up_server_logging(log_format: LogFormat) -> None:
    """Everything goes to stdout: Railway marks every plain line on stderr as an error."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if log_format == "json" else TextFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.WARNING)
    for name in ("flightsearch", "uvicorn"):
        logging.getLogger(name).setLevel(logging.INFO)
