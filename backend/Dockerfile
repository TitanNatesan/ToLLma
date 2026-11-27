FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/src \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

# First install dependencies only (cached until pyproject.toml or uv.lock change)
COPY pyproject.toml README.md uv.lock* ./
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
