# The API. It has no login: never give this service a public address.
FROM python:3.13-slim-trixie AS cities
COPY scripts/download_cities.py ./
RUN python download_cities.py /cities.mmdb

FROM ghcr.io/astral-sh/uv:0.13.7-python3.13-trixie-slim AS build
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie
COPY --from=build /app/.venv /app/.venv
COPY --from=cities /cities.mmdb /app/cities.mmdb
ENV CITY_DATABASE=/app/cities.mmdb LOG_FORMAT=json
RUN useradd --system app
USER app
EXPOSE 8000
# An empty host listens on both IPv4 and IPv6; a host's private network can use either.
CMD ["/app/.venv/bin/flightsearch", "serve", "--host", "", "--port", "8000"]
