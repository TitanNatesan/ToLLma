"""Health endpoints. No business logic, no auth."""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from tollms.db.session import engine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def readiness() -> JSONResponse:
    """Functional readiness: 503 (never 200-ok) when Postgres is unreachable.

    ``/health`` stays the open liveness probe; compose probes this endpoint
    so an unreachable database reports unhealthy instead of hiding behind
    a 200 + ``degraded`` body.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        # warning, not exception: a down database is an expected degraded
        # state (M7), not an app bug — no traceback spam in the logs.
        logger.warning("readiness check: database unreachable")
        return JSONResponse(status_code=503,
                            content={"status": "degraded",
                                     "database": "unreachable"})
    return JSONResponse(status_code=200,
                        content={"status": "ok",
                                 "database": "reachable"})


@router.get("/health/cache")
async def cache_health() -> dict:
    """Valkey status + client-side hit ratio. Degraded (not 500) when down —
    PostgreSQL stays authoritative, so the app works without cache."""
    from tollms.services.cache import client as cache_client
    from tollms.services.cache.metrics import metrics

    reachable = await cache_client.ping()
    info = await cache_client.server_info() if reachable else {}
    snapshot = metrics.snapshot()
    return {
        "status": "healthy" if reachable else "degraded",
        "hit_rate": snapshot["hit_rate"],
        "keys": info.get("keys", 0),
        "metrics": snapshot,
        "server": {
            "version": info.get("version"),
            "mode": info.get("mode"),
            "uptime_seconds": info.get("uptime_seconds"),
            "used_memory_human": info.get("used_memory_human"),
            "connected_clients": info.get("connected_clients"),
            "latency_ms": info.get("latency_ms"),
        }
        if info
        else None,
    }
