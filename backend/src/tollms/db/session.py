"""Database engine and session factory.

Single QueuePool engine shared by every DB-touching deployable (monolith,
gateway_app, platform_app); per-deployable sizing is env-driven
(DB_POOL_SIZE / DB_MAX_OVERFLOW / DB_POOL_TIMEOUT_S / DB_POOL_RECYCLE_S,
BE-13). provider-runtime opens no engine by design (its same-process
credential reads borrow this factory's SessionLocal only, until CUTOVER
deletes them).
"""

import asyncio
from typing import Any, Callable

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tollms.core.config import get_settings

settings = get_settings()
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout_s,
    pool_recycle=settings.db_pool_recycle_s,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


async def run_db_sync(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Run one blocking sync-Session call off the event loop (BE-05).

    No async DB driver is installed (asyncpg would be a new dependency),
    so async handlers keep the shared sync engine and offload each
    blocking call to a worker thread. The caller awaits, so the
    request-scoped session is never touched concurrently — sequential
    cross-thread use only. Pooling is untouched (BE-13 stays separate).
    """
    return await asyncio.to_thread(func, *args, **kwargs)
