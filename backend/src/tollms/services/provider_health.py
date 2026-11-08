"""Provider health engine: validation probing + active-provider listing.

Owns the cache/probe/scrub/persist cycle for credential validation so both
the ``api.providers`` feature service and the operations scheduler compose
one implementation. Takes resolved ORM rows (scoping and org permissions
stay with the feature service); returns plain tuples. This package never
imports from ``tollms.api``.
"""

import json
import logging
import re
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.crypto import decrypt
from tollms.services.cache import constants as cache_ttl
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.gateway.factory import build_adapter
from tollms.models.provider import Provider

logger = logging.getLogger(__name__)

VALIDATION_MESSAGE_MAX_LENGTH = 500

_SK_RE = re.compile(r"sk-[A-Za-z0-9_-]{8,}")
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/=]+", re.IGNORECASE)
_API_KEY_VALUE_RE = re.compile(r"(api[_-]?key\s*[:=]\s*['\"]?)[^\s'\";,]+", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")
# Bare query-param secrets (?key= / &token= / ?api_key=) with non-sk values.
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api[_-]?key|access_token|token|key)=)([^&\s'\";,]+)", re.IGNORECASE
)
# Header-style secrets (x-api-key: / token:) with non-sk values.
_HEADER_SECRET_RE = re.compile(
    r"((?:x-api-key|token)\s*:\s*)([^\s,;'\"]+)", re.IGNORECASE
)
# JSON bodies ({"api_key": "..."}) with non-sk values.
_JSON_API_KEY_RE = re.compile(
    r'((["\'])api[_-]?key\2\s*:\s*["\'])[^"\']+', re.IGNORECASE
)


def sanitize_validation_message(message: str | None) -> str | None:
    """Scrub secret material from a validation message before persisting.

    Probe errors can echo credentials (rejected keys, bearer tokens, URLs
    carrying userinfo), and the message is surfaced on the admin providers
    endpoint — so redact key-like tokens and URL userinfo, then truncate.
    Only the text is rewritten; the valid/invalid status is untouched.
    """
    if not message:
        return message
    scrubbed = _SK_RE.sub("[redacted]", message)
    scrubbed = _BEARER_RE.sub("Bearer [redacted]", scrubbed)
    scrubbed = _API_KEY_VALUE_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _QUERY_SECRET_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _HEADER_SECRET_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _JSON_API_KEY_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _URL_USERINFO_RE.sub(r"\1[redacted]@", scrubbed)
    return scrubbed[:VALIDATION_MESSAGE_MAX_LENGTH]


def decrypted_credentials(provider: Provider) -> dict:
    """Provider credentials plaintext (decrypt-only; scoping stays upstream)."""
    return json.loads(decrypt(provider.credentials_encrypted))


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
    """Validate via the adapter and persist the result on the provider.

    Fresh validations are cached for cache_ttl.VALIDATION seconds; cache
    hits return the last result without re-probing or rewriting the DB.
    Calls with an explicit transport (tests) always probe live.
    `adapter_factory` (same ``(provider, model, creds, transport)`` shape
    as the gateway factory) is an injectable test seam — production callers
    leave it None.
    """
    build = adapter_factory or build_adapter
    manager = get_manager()
    if transport is None:
        hit = await manager.get(cache_keys.provider_validation(provider.id))
        if isinstance(hit, dict) and "valid" in hit:
            logger.info("provider %s validation: cache hit", provider.id)
            return bool(hit["valid"]), str(hit.get("message", "")), float(hit.get("latency_ms", 0))
    adapter = build(provider, None, decrypted_credentials(provider), transport)
    try:
        valid, message, latency = await adapter.validate_credentials()
    except Exception as e:
        logger.exception("provider %s validation crashed", provider.id)
        valid, message, latency = False, f"validation failed: {e}", 0
    # Probe errors may echo secrets; scrub before persisting, caching,
    # returning or logging so the admin `validation_message` never stores them.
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
