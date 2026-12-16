"""Health endpoints. No business logic, no auth."""

import logging
import re
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from tollms.db.session import engine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

_VERSION_REVISION = re.compile(r"^revision[^=\n]*=\s*['\"]([^'\"]+)['\"]", re.M)
_VERSION_DOWN = re.compile(r"^down_revision[^=\n]*=\s*(.+)$", re.M)
_VERSION_QUOTED = re.compile(r"['\"]([^'\"]+)['\"]")


def _versions_dir() -> Path | None:
    """Locate ``backend/alembic/versions`` from the running package layout."""
    here = Path(__file__).resolve()
    for base in (here, *here.parents):
        candidate = base / "alembic" / "versions"
        if candidate.is_dir():
            return candidate
    return None


@lru_cache(maxsize=1)
def _expected_heads() -> frozenset[str] | None:
    """Migration heads declared in code (``None`` when unreadable).

    Parsed from the alembic script directory — revisions never referenced as
    another script's ``down_revision``. No new dependency; plain regex over
    the version files (handles str and tuple ``down_revision``).
    """
    versions = _versions_dir()
    if versions is None:
        return None
    revisions: set[str] = set()
    downs: set[str] = set()
    for script in sorted(versions.glob("*.py")):
        try:
            source = script.read_text(encoding="utf-8")
        except OSError:
            return None
        match = _VERSION_REVISION.search(source)
        if match:
            revisions.add(match.group(1))
        down = _VERSION_DOWN.search(source)
        if down:
            downs.update(_VERSION_QUOTED.findall(down.group(1)))
    return frozenset(revisions - downs)


@router.get("/health/live")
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
            try:
                live = sorted(
                    {row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))}
                )
            except Exception:
                # Missing/empty alembic_version (fresh, never-migrated DB).
                live = []
            try:
                catalog_seeded = (conn.execute(text("SELECT COUNT(*) FROM provider_catalog")).scalar() or 0) > 0
            except Exception:
                # Fresh-dev rationale: the catalog count is REPORTED only and
                # never gates readiness — an empty catalog on a fresh dev DB
                # must not read as unready.
                catalog_seeded = False
    except Exception:
        # warning, not exception: a down database is an expected degraded
        # state (M7), not an app bug — no traceback spam in the logs.
        logger.warning("readiness check: database unreachable")
        return JSONResponse(status_code=503,
                            content={"status": "degraded",
                                     "database": "unreachable"})
    expected = _expected_heads()
    migration = {"expected": sorted(expected) if expected is not None else None, "live": live}
    if expected is None or sorted(expected) != live:
        logger.error("readiness check: migration version mismatch (expected=%s live=%s)", migration["expected"], live)
        return JSONResponse(status_code=503,
                            content={"status": "degraded",
                                     "database": "reachable",
                                     "migration": migration,
                                     "catalog_seeded": catalog_seeded})
    return JSONResponse(status_code=200,
                        content={"status": "ok",
                                 "database": "reachable",
                                 "migration": migration,
                                 "catalog_seeded": catalog_seeded})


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
