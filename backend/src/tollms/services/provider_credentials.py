"""Provider credential access + scoped lookup + failure-triggered revalidation.

Canonical home (PY-01 cycle 5 break-out) for `decrypted_credentials`,
`get_provider` and `request_revalidation`, moved verbatim from
`tollms.api.providers.service` so `tollms.api.models.service` and the
gateway / public-gateway / agent-runs / guardrails consumers depend downward
only (services never import api). `tollms.api.providers.service` re-exports
these names so existing importers keep working.
"""

import copy
import hashlib
import inspect
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from tollms.core.crypto import decrypt
from tollms.core.exceptions import ApplicationException, ErrorCode, NotFoundError
from tollms.models.provider import Provider
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.adapters.factory import build_adapter
from tollms.services.observability.events import emit
from tollms.services.orgs.membership import list_active_org_ids
from tollms.services.provider_health import check_provider

logger = logging.getLogger(__name__)


# PERF-02: short-TTL in-process cache for decrypted credentials. Fernet
# decrypt + JSON parse runs per gateway request (adapter build), per
# transcriber call and per credential read; cache the plaintext mapping for
# _DECRYPTED_CACHE_TTL_SECONDS keyed by (provider.id, sha256(ciphertext))
# so a credential rotation naturally misses. Write sites that replace
# credentials_encrypted MUST call invalidate_decrypted_credentials
# (see call-site list in its docstring). Plaintext is never logged.
_DECRYPTED_CACHE_TTL_SECONDS = 120
_DECRYPTED_CACHE_MAX_ENTRIES = 1024
_decrypted_cache: dict[tuple, tuple[float, dict]] = {}
_decrypted_cache_lock = threading.Lock()


def _decrypted_cache_key(provider: Provider) -> tuple:
    ciphertext = provider.credentials_encrypted or ""
    digest = hashlib.sha256(ciphertext.encode("utf-8")).hexdigest()
    return (provider.id, digest)


def invalidate_decrypted_credentials(provider_id: uuid.UUID) -> None:
    """Drop cached plaintext for one provider after a credential write.

    Call from every write site that replaces credentials_encrypted (all
    live outside this module): ``reencrypt_provider_credentials`` (KEK
    rotation on read), ``create_provider``, ``update_provider``,
    ``delete_provider`` (soft-delete writes no credential, but any cached
    plaintext must go), and ``register_provider`` in
    ``api/providers/service.py``, plus the org-provider create path in
    ``api/providers/organization_service.py`` (defensive; a fresh id is
    rarely cached). Deletes should call this too.
    """
    with _decrypted_cache_lock:
        for key in [k for k in _decrypted_cache if k[0] == provider_id]:
            del _decrypted_cache[key]


def decrypted_credentials(provider: Provider) -> dict:
    """Decrypted credential mapping for one provider row.

    Results are cached in-process for ``_DECRYPTED_CACHE_TTL_SECONDS``,
    keyed by (provider id, sha256 of the ciphertext) so a credential
    rotation naturally misses; the cache is capped at
    ``_DECRYPTED_CACHE_MAX_ENTRIES`` with expired-entry eviction first.
    Callers always receive a copy they may mutate safely. Plaintext is
    never logged."""
    key = _decrypted_cache_key(provider)
    now = time.monotonic()
    with _decrypted_cache_lock:
        entry = _decrypted_cache.get(key)
        if entry is not None:
            expires_at, cached = entry
            if expires_at > now:
                return copy.deepcopy(cached)
            del _decrypted_cache[key]
    fresh = json.loads(decrypt(provider.credentials_encrypted))
    with _decrypted_cache_lock:
        if len(_decrypted_cache) >= _DECRYPTED_CACHE_MAX_ENTRIES:
            for k, (exp, _) in list(_decrypted_cache.items()):
                if exp <= now:
                    del _decrypted_cache[k]
            while len(_decrypted_cache) >= _DECRYPTED_CACHE_MAX_ENTRIES:
                _decrypted_cache.pop(next(iter(_decrypted_cache)))
        _decrypted_cache[key] = (now + _DECRYPTED_CACHE_TTL_SECONDS, copy.deepcopy(fresh))
    return fresh


def get_provider(
    db: Session, provider_id: uuid.UUID, user_id: uuid.UUID | None = None,
    *, personal_only: bool = False,
) -> Provider:
    """Fetch one provider or raise a 404 oracle (never leaks existence).

    `personal_only` (personal registry endpoints): org-owned rows 404 even
    for org members — use the org endpoints for org rows. Validate/discover
    keep dual visibility (personal_only=False) because the org UI reuses
    them perm-gated via `_require_org_provider_perm`.
    """
    provider = db.get(Provider, provider_id)
    if provider is None or provider.is_deleted:
        raise NotFoundError(f"provider {provider_id} not found")
    if personal_only and provider.org_id is not None:
        raise NotFoundError(f"provider {provider_id} not found")
    if user_id is None:
        return provider  # unscoped (internal/tests): no ownership check
    if provider.org_id is not None:
        # Org-scoped: visible only inside one of the caller's ACTIVE orgs.
        # (Scope is decided by org_id alone; user_id on org rows is audit.)
        if provider.org_id not in list_active_org_ids(db, user_id):
            raise NotFoundError(f"provider {provider_id} not found")
        return provider
    if provider.user_id != user_id:
        raise NotFoundError(f"provider {provider_id} not found")
    return provider


# Failure-triggered revalidation: minimum interval per provider between
# revalidation probes (Valkey throttle). Stops a burst of gateway failures
# from hammering the provider with validate calls.
REVALIDATION_COOLDOWN_SECONDS = 300

# Only these failure codes suggest the stored validation state is stale and
# worth re-probing. Every other code (rate limits, not-found, user errors)
# never triggers a revalidation.
_REVALIDATION_CODES = frozenset(
    {ErrorCode.INVALID_CREDENTIALS, ErrorCode.TIMEOUT, ErrorCode.MODEL_UNAVAILABLE}
)


async def request_revalidation(
    db: Session,
    provider_id: uuid.UUID,
    reason: ErrorCode | str | ApplicationException | None,
    *,
    probe=None,
) -> bool:
    """Best-effort revalidation after a classified gateway failure. Never raises.

    Triggers ONLY for INVALID_CREDENTIALS, TIMEOUT and MODEL_UNAVAILABLE —
    codes that suggest the stored validation state is stale. All other codes
    (and success paths — callers never invoke this on success) return False
    without probing.

    Throttled per provider via Valkey (`REVALIDATION_COOLDOWN_SECONDS`
    minimum interval); a throttled call returns False without probing.

    `probe` is an injectable ``async (db, provider_id)`` callable (tests pass
    a fake). When None (production default): under PYTEST_CURRENT_TEST it only
    emits an event + log (zero network); otherwise it clears the validation
    result cache and runs the same fresh probe `validate_provider` performs
    (unscoped fetch + check_provider), inlined here so services/ never
    imports tollms.api.

    Returns True when a probe was requested (or pytest short-circuited).
    """
    code: ErrorCode | None = None
    if isinstance(reason, ErrorCode):
        code = reason
    elif isinstance(reason, ApplicationException):
        code = reason.code if isinstance(reason.code, ErrorCode) else None
    elif isinstance(reason, str):
        try:
            code = ErrorCode(reason)
        except ValueError:
            code = None
    elif reason is not None:
        maybe = getattr(reason, "code", None)
        if isinstance(maybe, ErrorCode):
            code = maybe
    if code not in _REVALIDATION_CODES:
        return False
    manager = get_manager()
    throttle_key = cache_keys.provider_revalidation(provider_id)
    try:
        seen = await manager.get(throttle_key)
    except Exception:
        logger.warning("provider %s revalidation throttle read failed", provider_id, exc_info=True)
        seen = None
    if seen is not None:
        logger.info("provider %s revalidation throttled (%s)", provider_id, code.value)
        return False
    try:
        await manager.set(
            throttle_key,
            {"at": datetime.now(timezone.utc).isoformat()},
            ttl=REVALIDATION_COOLDOWN_SECONDS,
        )
    except Exception:
        logger.warning("provider %s revalidation throttle write failed", provider_id, exc_info=True)
    if probe is not None:
        try:
            result = probe(db, provider_id)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("provider %s revalidation probe failed", provider_id)
            return False
        emit("provider.revalidation", provider_id=str(provider_id), code=code.value)
        logger.info("provider %s revalidation probed (%s)", provider_id, code.value)
        return True
    if os.getenv("PYTEST_CURRENT_TEST"):
        emit("provider.revalidation", provider_id=str(provider_id), code=code.value)
        logger.info("provider %s revalidation skipped under pytest (%s)", provider_id, code.value)
        return True
    try:
        # Force a fresh probe past the validate_provider result cache.
        await manager.delete(cache_keys.provider_validation(provider_id))
    except Exception:
        logger.warning("provider %s revalidation cache clear failed", provider_id, exc_info=True)
    try:
        # Same body as api.providers.validate_provider(user_id=None):
        # unscoped fetch (no perm gate on the unscoped path) + fresh probe.
        provider = get_provider(db, provider_id)
        await check_provider(db, provider, None, adapter_factory=build_adapter)
    except Exception:
        logger.exception("provider %s revalidation failed", provider_id)
        return False
    emit("provider.revalidation", provider_id=str(provider_id), code=code.value)
    logger.info("provider %s revalidation finished (%s)", provider_id, code.value)
    return True
