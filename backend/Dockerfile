FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

RUN export UV_LINK_MODE=copy

WORKDIR /backend
COPY pyproject.toml uv.lock ./
COPY alembic.ini prestart.py ./
COPY ./alembic ./alembic
COPY ./app ./app

# Development Profile
FROM base AS dev
RUN uv sync --frozen --dev
CMD ["sh", "-c", "uv run python prestart.py && exec uv run fastapi dev app/main.py --host 0.0.0.0"]

# Production Profile
FROM base AS prod
RUN uv sync --frozen --no-dev
CMD ["sh", "-c", "uv run python prestart.py && exec uv run fastapi run app/main.py --host 0.0.0.0 --port 8000"]
