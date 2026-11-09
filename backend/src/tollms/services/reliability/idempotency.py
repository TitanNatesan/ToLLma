"""Idempotency-Key handling for POST /v1/* (and the internal gateway).

Valkey-backed, no new tables. One idempotency record per (api key,
idempotency key):

* ``begin`` atomically claims the key (SET NX). The winner executes; a
  duplicate with a different request fingerprint gets 422; a duplicate of a
  completed request replays the stored outcome with zero provider I/O and
  zero accounting touch; a duplicate of an in-flight request polls briefly
  for completion, else 409 + Retry-After (never a second execution).
* ``complete`` stores the JSON-safe outcome (24h TTL). ``fail`` drops the
  claim so a retry executes fresh.
* Valkey outages fail open: every duplicate executes (today's behavior).

Accounting invariant: replay and wait paths never call ``limits`` — the
winner's reservation/reconciliation in ``limits.py`` stays the single
ledger. Losers never reserve, so duplicates cannot double-spend.
"""

import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from tollms.core.exceptions import ConflictError, ValidationError
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.cache.serializers import encode

logger = logging.getLogger(__name__)

__all__ = [
    "normalize_key",
    "fingerprint",
    "begin",
    "complete",
    "fail",
    "wait_for_result",
    "replay_response",
    "Claim",
    "IN_PROGRESS_TTL",
    "COMPLETED_TTL",
    "WAIT_TIMEOUT",
    "MAX_KEY_LENGTH",
]

_SECTION = "idem"
IN_PROGRESS_TTL = 600  # long-run generations (video) stay claimed
COMPLETED_TTL = 24 * 3600  # replay window for completed outcomes
WAIT_TIMEOUT = 30.0  # duplicate poll horizon before 409
WAIT_INTERVAL = 0.05
MAX_KEY_LENGTH = 128

_KEY_RE = re.compile(r"^[A-Za-z0-9:_\-.]{1,128}$")


def normalize_key(raw: str | None) -> str | None:
    """Header value -> claim key, or None when absent.

    Overlong or shape-bad keys raise 422 instead of truncating or silently
    disabling dedup: silent truncation would map distinct keys onto one
    claim and replay the wrong outcome, and silent dedup-disable would run
    a duplicate the caller believed was guarded.
    """
    if raw is None:
        return None
    try:
        clean = str(raw).strip()
    except Exception:
        return None
    if not clean:
        return None
    if len(clean) > MAX_KEY_LENGTH:
        raise ValidationError(
            f"idempotency key exceeds {MAX_KEY_LENGTH} characters"
        )
    if not valid_key_shape(clean):
        raise ValidationError("invalid idempotency key shape")
    return clean


def valid_key_shape(key: str) -> bool:
    """Opaque client keys stay printable/safe for Valkey key composition."""
    try:
        return bool(_KEY_RE.match(key))
    except Exception:
        return False


def fingerprint(parts: dict[str, Any]) -> str:
    """Stable sha256 over the request shape that the key must map to."""
    try:
        canonical = json.dumps(parts, sort_keys=True, default=str)
    except Exception:
        canonical = str(parts)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Claim:
    """Winner handle. ``status`` is execute | replay | wait."""

    status: str  # "execute" | "replay" | "wait"
    redis_key: str
    stored: dict[str, Any] | None = None
    fingerprint: str = ''


def _record_key(key_id: uuid.UUID | str, idem_key: str) -> str:
    return cache_keys._key(_SECTION, f"{key_id}:{idem_key}")  # noqa: SLF001


async def _raw_client():
    try:
        return await get_manager().resolved_client()
    except Exception:
        logger.warning("idempotency: client resolve failed (fail-open)", exc_info=True)
        return None


async def begin(
    key_id: uuid.UUID | str,
    idem_key: str | None,
    fingerprint_hex: str,
) -> Claim | None:
    """Claim the key or resolve a duplicate. None = execute without dedup
    (no key supplied or cache unavailable — today's behavior). Shape-bad
    keys never reach here silently: ``normalize_key`` rejects them with
    422 before the claim (the shape re-check below stays a backstop)."""
    normalized = normalize_key(idem_key)
    if normalized is None:
        return None
    if not valid_key_shape(normalized):
        raise ValidationError("invalid idempotency key shape")
    client = await _raw_client()
    if client is None:
        return None
    redis_key = _record_key(key_id, normalized)
    payload = encode({"status": "in-progress", "fingerprint": fingerprint_hex})
    try:
        claimed = await client.set(redis_key, payload, ex=IN_PROGRESS_TTL, nx=True)
    except Exception:
        logger.warning("idempotency: claim failed (fail-open)", exc_info=True)
        return None
    if claimed:
        return Claim(status="execute", redis_key=redis_key, fingerprint=fingerprint_hex)
    try:
        stored = await get_manager().get(redis_key)
    except Exception:
        logger.warning("idempotency: claim read failed (fail-open)", exc_info=True)
        return None
    if not isinstance(stored, dict):
        return Claim(status="wait", redis_key=redis_key)
    if stored.get("fingerprint") != fingerprint_hex:
        raise ValidationError("idempotency key already used for a different request")
    if stored.get("status") == "completed":
        return Claim(status="replay", redis_key=redis_key, stored=stored)
    if stored.get("status") == "failed":
        # Winner died mid-request: allow one fresh execution by re-claiming.
        # Bounded single retry (delete + one NX claim, no recursion): the NX
        # stays the single-winner arbiter, a lost race falls through to wait
        # instead of recursing unboundedly.
        payload = encode({"status": "in-progress",
                          "fingerprint": fingerprint_hex})
        try:
            await client.delete(redis_key)
        except Exception:
            logger.warning("idempotency: stale claim clear failed",
                           exc_info=True)
            return None
        try:
            claimed = await client.set(
                redis_key, payload, ex=IN_PROGRESS_TTL, nx=True)
        except Exception:
            logger.warning("idempotency: re-claim failed (fail-open)",
                           exc_info=True)
            return None
        if claimed:
            return Claim(status="execute", redis_key=redis_key,
                         fingerprint=fingerprint_hex)
        return Claim(status="wait", redis_key=redis_key)
    return Claim(status="wait", redis_key=redis_key)


async def wait_for_result(redis_key: str, timeout: float = WAIT_TIMEOUT) -> dict[str, Any] | None:
    """Poll an in-flight claim for completion. Returns the stored outcome,
    or None when it never completes in time (caller 409s). Never raises."""
    deadline = time.monotonic() + max(0.1, timeout)
    try:
        while time.monotonic() < deadline:
            try:
                stored = await get_manager().get(redis_key)
            except Exception:
                return None
            if isinstance(stored, dict) and stored.get("status") == "completed":
                return stored
            if isinstance(stored, dict) and stored.get("status") == "failed":
                return None
            await _sleep(WAIT_INTERVAL)
    except Exception:
        logger.warning("idempotency: wait failed", exc_info=True)
    return None


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


async def complete(redis_key: str, outcome: dict[str, Any]) -> None:
    """Store the winner's outcome for replays. Never raises."""
    try:
        record = {"status": "completed", **outcome}
        await get_manager().set(redis_key, record, ttl=COMPLETED_TTL)
    except Exception:
        logger.warning("idempotency: complete failed", exc_info=True)


async def fail(redis_key: str) -> None:
    """Drop the claim after a failed execution so retries run fresh. The
    winner's reservation refund stays in ``limits`` (single ledger)."""
    try:
        await get_manager().set(
            redis_key, {"status": "failed", "at": time.time()}, ttl=60
        )
    except Exception:
        logger.warning("idempotency: fail mark failed", exc_info=True)


def replay_response(stored: dict[str, Any]) -> dict[str, Any]:
    """Stored outcome -> outcome payload (JSON-safe). Never raises."""
    try:
        outcome = dict(stored.get("outcome") or {})
        outcome["replayed"] = True
        return outcome
    except Exception:
        logger.warning("idempotency: replay decode failed", exc_info=True)
        return {}


def conflict_in_progress(retry_after: int = 5) -> ConflictError:
    """409 for duplicates of an in-flight request that outlast the wait."""
    return ConflictError("duplicate request in progress", retry_after=retry_after)
