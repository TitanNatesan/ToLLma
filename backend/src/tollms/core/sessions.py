"""Valkey session store (split from core.security).

Sessions live in Valkey (`session:{sid}`, absolute-lifetime TTL); logout
deletes the session, which invalidates both tokens. Refresh rotation: every
refresh mints a new `jti`, stores it on the session record, and invalidates
the presented one. A stale `jti` (or any use of an unexpired refresh for an
unknown session) revokes the whole family.
"""

import ipaddress
import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Protocol

from fastapi import Request

from tollms.core.config import get_settings

logger = logging.getLogger(__name__)


# --- ports (PY-04): core never imports tollms.services -----------------------
# The Valkey store and the observability emitter are injected by the api layer
# (tollms.api.lifespan.configure_core_ports). The allowed direction is
# services->core, never core->services.
class SessionStore(Protocol):
    """Structural subset of the services.cache CacheManager used by sessions."""

    async def get(self, key: str) -> Any: ...
    async def set(self, key: str, value: Any, ttl: int | None = None) -> bool: ...
    async def delete(self, *keys: str) -> int: ...
    async def sadd(self, key: str, *members: str) -> int: ...
    async def smembers(self, key: str) -> "set[str]": ...
    async def mget(self, keys: list[str]) -> list[Any]: ...
    async def srem(self, key: str, *members: str) -> int: ...
    async def expire(self, key: str, ttl: int) -> bool: ...


_store: SessionStore | None = None
_emitter: Callable[..., None] | None = None


def configure_session_store(store: SessionStore) -> None:
    """Inject the Valkey session store (services.cache manager)."""
    global _store
    _store = store


def reset_session_store() -> None:
    """Drop the injected store (tests)."""
    global _store
    _store = None


def configure_session_emitter(emitter: Callable[..., None] | None) -> None:
    """Inject the observability emitter (services.observability emit)."""
    global _emitter
    _emitter = emitter


def _store_or_raise() -> SessionStore:
    """Injected store or fail-closed 503 (sessions require Valkey)."""
    from tollms.core.exceptions import ServiceUnavailableError

    if _store is None:
        logger.error("session store unwired, denying session path")
        raise ServiceUnavailableError("authentication temporarily unavailable")
    return _store


def _store_or_none() -> SessionStore | None:
    """Injected store, or None for fail-open read paths (same as Valkey-down)."""
    return _store


def _emit_event(event: str, **fields: Any) -> None:
    """Fail-open observability hook; no-op until the api layer injects emit."""
    emitter = _emitter
    if emitter is None:
        return
    try:
        emitter(event, **fields)
    except Exception:
        logger.warning("session event hook failed: event=%s", event, exc_info=True)


def _key(section: str, identifier: str) -> str:
    # Mirrors the services.cache.keys layout (`tollma:<section>:...`);
    # duplicated here so core stays import-free. The canonical registry lives
    # in services/cache/keys.py; the wire format must not drift.
    return f"tollma:{section}:{identifier}"


def _session_key(session_id: str) -> str:
    return _key("session", session_id)


def _user_sessions_key(user_id: object) -> str:
    return _key("sessions", str(user_id))

_ACTIVITY_TOUCH_INTERVAL = 60  # seconds; keeps last_seen fresh without a Valkey write per request


def _trusted_proxy_nets() -> list:
    """Extra trusted proxy peers from `TRUSTED_PROXIES` (IPs or CIDRs, comma-separated)."""
    nets = []
    try:
        raw = get_settings().trusted_proxies
    except Exception:
        return nets
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning("ignoring unparsable TRUSTED_PROXIES entry: %r", part)
    return nets


def _peer_trusted(peer: str) -> bool:
    """True when X-Forwarded-For may be honored from this direct peer.

    Loopback, private (RFC 1918, incl. the docker bridge), and link-local peers
    are trusted by default — the backend normally sits behind such a hop.
    Anything else must be listed in TRUSTED_PROXIES; unparseable peers never
    trust XFF. No new deps (stdlib `ipaddress` only).
    """
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_private:
        return True
    try:
        return any(addr in net for net in _trusted_proxy_nets())
    except TypeError:
        return False


def gateway_client_ip(request: Request) -> str:
    """Policy-grade client IP: XFF only behind a trusted peer, else direct peer.

    Never trust X-Forwarded-For blindly — any client can forge it. When the
    direct TCP peer is loopback/private or listed in TRUSTED_PROXIES, the
    leftmost XFF entry is the real client; otherwise the peer itself is used.
    """
    peer = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded and peer and _peer_trusted(peer):
        first = forwarded.split(",")[0].strip()
        if first:
            return first[:64]
    if peer:
        return peer[:64]
    # No direct peer (tests/proxy misconfig): never elect XFF — an untrusted
    # or empty peer must not choose the client identity. Policy treats the
    # missing IP as fail-closed when the key has IP rules (key_policy).
    return ""


def client_meta(request: Request) -> dict[str, str]:
    """Coarse device metadata for the session-management UI. Never trusted for auth."""
    return {"user_agent": request.headers.get("user-agent", "")[:512], "ip": gateway_client_ip(request)[:64]}


def _session_ttl_seconds() -> int:
    """Valkey TTL bounds the whole rotation chain (absolute lifetime)."""
    return max(1, get_settings().session_absolute_lifetime_days) * 86400


def _parse_session_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _mask_session_email(email: str) -> str:
    """Masked email for audit logs (mirrors auth service; avoids a cycle)."""
    local, _, domain = (email or "").partition("@")
    if not domain:
        return "***"
    if len(local) <= 2:
        return f"{local[:1]}***@{domain}"
    return f"{local[0]}***{local[-1]}@{domain}"


def _mask_session_ip(ip: str) -> str:
    """Masked IP for audit logs: last IPv4 octet hidden, all else redacted."""
    text = (ip or "").strip()
    if not text:
        return "unknown"
    if "." in text:
        head, _, _ = text.rpartition(".")
        return f"{head}.***" if head else "***"
    return "***"


def _session_last_active(session: dict) -> datetime | None:
    return _parse_session_time(session.get("last_active")) or _parse_session_time(
        session.get("last_seen")
    )


def session_absolute_expired(session: dict) -> bool:
    """True past the absolute lifetime. Legacy records without created_at pass."""
    created = _parse_session_time(session.get("created_at"))
    if created is None:
        return False
    lifetime = max(1, get_settings().session_absolute_lifetime_days) * 86400
    return (datetime.now(timezone.utc) - created).total_seconds() >= lifetime


def session_idle_expired(session: dict) -> bool:
    """True past the idle timeout. Legacy records without activity pass."""
    last_active = _session_last_active(session)
    if last_active is None:
        return False
    idle = max(1, get_settings().session_idle_timeout_hours) * 3600
    return (datetime.now(timezone.utc) - last_active).total_seconds() >= idle


def session_bounds_error(session: dict) -> str | None:
    """'absolute' | 'idle' | None. Single check for get_current_user + refresh."""
    if session_absolute_expired(session):
        return "absolute"
    if session_idle_expired(session):
        return "idle"
    return None


def _remaining_session_ttl(session: dict) -> int:
    """Remaining absolute lifetime for Valkey TTL (floored so keys die promptly)."""
    created = _parse_session_time(session.get("created_at"))
    if created is None:
        return _session_ttl_seconds()
    age = (datetime.now(timezone.utc) - created).total_seconds()
    return max(60, int(_session_ttl_seconds() - age)) if age < _session_ttl_seconds() else 60


async def create_session(
    user_id: uuid.UUID,
    email: str,
    login_method: str,
    *,
    user_agent: str | None = None,
    ip: str | None = None,
    refresh_jti: str | None = None,
) -> str:
    """Persist a Valkey session; returns the session id embedded in both tokens.

    Fail-closed: raises 503 when Valkey cannot persist (sessions require it).
    `refresh_jti` lets callers mint the first refresh token without an extra
    read; when omitted one is generated internally. Beyond the per-user cap
    the oldest sessions are destroyed.
    """
    from tollms.core.exceptions import ServiceUnavailableError

    session_id = uuid.uuid4().hex
    jti = refresh_jti or uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "user_id": str(user_id),
        "email": email,
        "login_method": login_method,
        "user_agent": user_agent or "",
        "ip": ip or "",
        "created_at": now,
        "last_seen": now,
        "last_active": now,
        "refresh_jti": jti,
    }
    store = _store_or_raise()
    stored = await store.set(_session_key(session_id), record, ttl=_session_ttl_seconds())
    if not stored:
        logger.error("session store unavailable, denying login: user_id=%s", user_id)
        raise ServiceUnavailableError("authentication temporarily unavailable")
    added = await store.sadd(_user_sessions_key(user_id), session_id)
    if not added:
        # Fresh sid cannot already be a member: 0 means the index write failed.
        await store.delete(_session_key(session_id))
        logger.error("session index unavailable, denying login: user_id=%s", user_id)
        raise ServiceUnavailableError("authentication temporarily unavailable")
    await store.expire(_user_sessions_key(user_id), _session_ttl_seconds() + 60)
    await enforce_session_cap(user_id, keep_session_id=session_id)
    logger.info(
        "new session: user_id=%s method=%s email=%s ip=%s",
        user_id, login_method, _mask_session_email(email), _mask_session_ip(ip or ""),
    )
    return session_id


async def get_session(session_id: str) -> dict | None:
    store = _store_or_none()
    if store is None:
        return None
    value = await store.get(_session_key(session_id))
    return value if isinstance(value, dict) else None


async def list_session_records(user_id: uuid.UUID, current_session_id: str | None = None) -> list[dict]:
    """Live sessions for one user, newest activity first. Prunes dead ids.

    `current_session_id` is computed by callers; not part of the cached value.
    """
    store = _store_or_none()
    if store is None:
        return []
    index = _user_sessions_key(user_id)
    session_ids = await store.smembers(index)
    if not session_ids:
        return []
    records: list[dict] = []
    values = await store.mget([_session_key(sid) for sid in sorted(session_ids)])
    stale: list[str] = []
    for sid, value in zip(sorted(session_ids), values):
        if not isinstance(value, dict):
            stale.append(sid)
            continue
        records.append({"session_id": sid, "current": sid == current_session_id, **value})
    if stale:
        await store.srem(index, *stale)
    records.sort(
        key=lambda r: str(r.get("last_active", r.get("last_seen", ""))), reverse=True
    )
    return records


async def revoke_all_user_sessions(user_id: uuid.UUID) -> int:
    """Destroy every live session for one user (reuse detection)."""
    store = _store_or_none()
    if store is None:
        return 0
    index = _user_sessions_key(user_id)
    session_ids = await store.smembers(index)
    revoked = 0
    for sid in session_ids:
        await store.delete(_session_key(sid))
        await store.srem(index, sid)
        revoked += 1
    if revoked:
        _emit_event("session.revoked_all", user_id=str(user_id), sessions_revoked=revoked)
    return revoked


async def enforce_session_cap(user_id: uuid.UUID, keep_session_id: str | None = None) -> int:
    """Destroy oldest sessions beyond the per-user cap. Returns evicted count."""
    max_sessions = max(1, get_settings().session_max_per_user)
    records = await list_session_records(user_id, keep_session_id)
    if len(records) <= max_sessions:
        return 0

    def _age_key(record: dict) -> tuple[str, str]:
        return (
            str(record.get("created_at", "")),
            str(record.get("last_active", record.get("last_seen", ""))),
        )

    newest_first = sorted(records, key=_age_key, reverse=True)
    keep = {str(r["session_id"]) for r in newest_first[:max_sessions]}
    if keep_session_id is not None:
        keep.add(keep_session_id)
        while len(keep) > max_sessions:
            # Keep set overflowed (keep was not among newest): evict the
            # oldest kept entry that is not the protected one.
            for candidate in sorted(
                (r for r in newest_first if str(r["session_id"]) in keep
                 and str(r["session_id"]) != keep_session_id),
                key=_age_key,
            ):
                keep.discard(str(candidate["session_id"]))
                break
            else:
                break
    evicted = 0
    for record in records:
        sid = str(record["session_id"])
        if sid not in keep:
            await destroy_session(sid)
            evicted += 1
    if evicted:
        logger.info("session cap enforced: user_id=%s evicted=%d", user_id, evicted)
        _emit_event("session.cap_enforced", user_id=str(user_id), evicted=evicted)
    return evicted


async def rotate_session_refresh(session_id: str, session: dict) -> str:
    """Store a fresh refresh jti + activity; returns the new jti for minting."""
    from tollms.core.exceptions import ServiceUnavailableError

    new_jti = uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    session["refresh_jti"] = new_jti
    session["last_seen"] = now
    session["last_active"] = now
    stored = await _store_or_raise().set(
        _session_key(session_id), session, ttl=_remaining_session_ttl(session)
    )
    if not stored:
        logger.error("session rotation store failed, denying refresh")
        raise ServiceUnavailableError("authentication temporarily unavailable")
    return new_jti


async def revoke_other_sessions(user_id: uuid.UUID, keep_session_id: str) -> int:
    """Destroy every live session except the caller's. Returns the count revoked."""
    store = _store_or_none()
    if store is None:
        return 0
    session_ids = await store.smembers(_user_sessions_key(user_id))
    revoked = 0
    for sid in session_ids:
        if sid == keep_session_id:
            continue
        await store.delete(_session_key(sid))
        await store.srem(_user_sessions_key(user_id), sid)
        revoked += 1
    if revoked:
        _emit_event("session.revoked_others", user_id=str(user_id), sessions_revoked=revoked)
    return revoked


async def touch_session(session_id: str) -> None:
    store = _store_or_none()
    if store is None:
        return
    key = _session_key(session_id)
    session = await store.get(key)
    if isinstance(session, dict):
        now = datetime.now(timezone.utc).isoformat()
        session["last_seen"] = now
        session["last_active"] = now
        await store.set(key, session, ttl=_remaining_session_ttl(session))


async def touch_session_throttled(session_id: str, session: dict) -> None:
    """Activity write-behind: refresh last_seen at most once per interval."""
    last_seen = session.get("last_active", session.get("last_seen"))
    if isinstance(last_seen, str):
        try:
            moment = datetime.fromisoformat(last_seen)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - moment).total_seconds() < _ACTIVITY_TOUCH_INTERVAL:
                return
        except ValueError:
            pass
    await touch_session(session_id)


async def destroy_session(session_id: str) -> None:
    store = _store_or_none()
    if store is None:
        return
    key = _session_key(session_id)
    session = await store.get(key)
    if isinstance(session, dict) and session.get("user_id"):
        await store.srem(_user_sessions_key(str(session["user_id"])), session_id)
        _emit_event("session.revoked", user_id=str(session["user_id"]))
    await store.delete(key)
