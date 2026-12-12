FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/src \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:latest@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 /uv /bin/uv

WORKDIR /app

# Dependency metadata shared by both targets (cached until pyproject.toml or
# uv.lock change).
COPY pyproject.toml README.md uv.lock* ./

# IN-03 prod target: no dev dependency group, no tests, no `--reload`, runs as
# non-root. INERT until selected explicitly (`--target prod`); compose pins
# `target: dev`, and `dev` stays the last stage so a bare `docker build`
# still yields today's dev image. Validate before any cutover:
#   docker build --target prod -t tollms-backend:prod ./backend
FROM base AS prod
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Copy source and install project package (prod deps only).
COPY src/ ./src/
COPY apps/ ./apps/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

COPY alembic.ini ./
COPY alembic/ ./alembic/

RUN useradd --system --no-create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app /opt/venv
USER appuser

EXPOSE 8000

# Production startup: apply migrations, then serve WITHOUT hot reload.
# Same CMD contract as dev (below); the Stage-1 deployables override the
# command per service (see docker-compose.yml).
CMD ["sh", "-c", "alembic upgrade heads && exec uvicorn tollms.main:app --host 0.0.0.0 --port 8000"]

# IN-03 dev target (default: last stage = default build output). Byte-identical
# behavior to the pre-split single-stage Dockerfile.
FROM base AS dev
# First install dependencies only (cached until pyproject.toml or uv.lock change)
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --group dev --no-install-project

# Copy source and install project package
COPY src/ ./src/
COPY apps/ ./apps/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --group dev

COPY alembic.ini ./
COPY alembic/ ./alembic/
COPY tests/ ./tests/

EXPOSE 8000

# Development startup: apply migrations, then serve with hot reload.
# Default CMD is the monolith (tollms.main:app). The Stage-1 deployables share
# this image and override the command per service (see docker-compose.yml):
#   gateway-python-legacy:  uvicorn apps.gateway_app.main:app --host 0.0.0.0 --port 8000
#   provider-runtime:  uvicorn apps.runtime_app.main:app --host 0.0.0.0 --port 8000
#   platform-workspace: uvicorn apps.platform_app.main:app --host 0.0.0.0 --port 8000
# PYTHONPATH covers both /app (apps.*) and /app/src (tollms.*).
CMD ["sh", "-c", "alembic upgrade heads && exec uvicorn tollms.main:app --host 0.0.0.0 --port 8000 --reload"]
