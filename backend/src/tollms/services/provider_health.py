"""Provider health engine: validation probing + active-provider listing.

Owns the cache/scrub/persist cycle for credential validation so both the
``api.providers`` feature service and the operations scheduler compose one
implementation. Takes resolved ORM rows (scoping and org permissions stay
with the feature service); returns plain tuples. This package never imports
from ``tollms.api``.

Probe execution routes through the canonical provider-runtime client
(``/internal/v1/probe`` with a broker credential_ref in production; embedded
adapter hook offline/tests).
"""

import logging
import traceback
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.sanitize import (
    VALIDATION_MESSAGE_MAX_LENGTH as VALIDATION_MESSAGE_MAX_LENGTH,
    sanitize_validation_message,
)
from tollms.models.provider import Provider
from tollms.services.cache import constants as cache_ttl
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager

logger = logging.getLogger(__name__)


def decrypted_credentials(provider: Provider) -> dict:
    """Compatibility shim delegating to the cached canonical decrypt helper."""
    from tollms.services.provider_credentials import decrypted_credentials as canonical

    return canonical(provider)


def list_active_providers(db: Session) -> list[Provider]:
    """Every live, active provider, oldest first (unscoped internal listing)."""
    stmt = (
        select(Provider)
        .where(Provider.is_deleted.is_(False), Provider.is_active.is_(True))
        .order_by(Provider.created_at)
    )
    return list(db.scalars(stmt))


async def check_provider(
    db: Session,
    provider: Provider,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    adapter_factory=None,
) -> tuple[bool, str, float]:
    """Validate through runtime probe and persist the result on the provider.

    Fresh validations are cached for cache_ttl.VALIDATION seconds; cache
    hits return the last result without re-probing or rewriting the DB.
    Calls with an explicit transport (tests) always probe live.
    ``adapter_factory`` is an offline test seam (same shape as the canonical
    factory); production callers leave it None.
    """
    from tollms.services.clients import provider_runtime as provider_runtime_client

    manager = get_manager()
    if transport is None:
        hit = await manager.get(cache_keys.provider_validation(provider.id))
        if isinstance(hit, dict) and "valid" in hit:
            logger.info("provider %s validation: cache hit", provider.id)
            return bool(hit["valid"]), str(hit.get("message", "")), float(hit.get("latency_ms", 0))

    request_id = uuid.uuid4().hex
    try:
        if provider_runtime_client.offline():
            credentials = decrypted_credentials(provider)
            factory = adapter_factory

            def offline_factory(provider_type_value, endpoint, model_identifier, creds, t=None):
                if factory is not None:
                    return factory(provider, None, creds, t if t is not None else transport)
                from tollms.services.adapters.factory import build_adapter

                return build_adapter(provider, None, creds, transport)

            result = await provider_runtime_client.probe(
                provider.provider_type.value,
                credentials=credentials,
                request_id=request_id,
                transport=transport,
                offline_adapter_factory=offline_factory,
            )
        else:
            result = await provider_runtime_client.probe(
                provider.provider_type.value,
                provider_id=provider.id,
                request_id=request_id,
            )
        valid, message, latency = result.valid, result.message, result.latency_ms
    except Exception as e:
        valid, message, latency = False, f"validation failed: {e}", 0.0
        scrubbed_trace = sanitize_validation_message(traceback.format_exc()) or "validation crashed"
        logger.error("provider %s validation crashed: %s", provider.id, scrubbed_trace)

    message = sanitize_validation_message(message) or ""
    checked_at = datetime.now(timezone.utc)
    provider.validation_status = "valid" if valid else "invalid"
    provider.validation_message = message
    provider.last_validated_at = checked_at
    db.commit()
    if transport is None:
        await manager.set(
            cache_keys.provider_validation(provider.id),
            {"valid": valid, "message": message, "latency_ms": latency, "checked_at": checked_at.isoformat()},
            ttl=cache_ttl.VALIDATION,
        )
    logger.info("provider %s validation: valid=%s (%s)", provider.id, valid, message)
    return valid, message, latency


async def run_health_sweep(
    db: Session,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    adapter_factory=None,
) -> dict[uuid.UUID, tuple[bool, str, float]]:
    """Validate every live, active provider. Per-provider exception-safe:
    one broken provider never aborts the sweep."""
    results: dict[uuid.UUID, tuple[bool, str, float]] = {}
    providers = list_active_providers(db)
    logger.info("provider health check: %d providers", len(providers))
    for provider in providers:
        try:
            ok, message, latency = await check_provider(
                db, provider, transport, adapter_factory=adapter_factory
            )
            results[provider.id] = (ok, message, latency)
            logger.info("provider health: %s valid=%s (%s)", provider.id, ok, message[:120])
        except Exception:
            logger.exception("provider health check failed: %s", provider.id)
    return results
