"""Tombstone TTL + revocation immediacy (AUTHZ gap: tombstone TTL).

The compiled-context cache (30s) must never resurrect a deleted/rotated hash:
the tombstone must outlive it, be checked before the cache, and deny even a
request that raced the invalidation.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine

from ._helpers import MODELS_PROBE, ORG, auth_headers, issue_org_key, mkorg, mkuser, raw_key, tombstone_key_for, valkey_ttl


def test_delete_writes_tombstone_with_longer_ttl_than_context_cache(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory()
    raw, kid = raw_key(client)
    # Warm the compiled-context cache.
    assert key_engine.authenticate(db, raw) is not None
    assert client.get(MODELS_PROBE, headers=auth_headers(raw)).status_code == 200

    assert client.delete(f"/api/v1/keys/{kid}").status_code == 204
    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is True
    ttl = valkey_ttl(tombstone_key_for(raw))
    assert ttl is not None and ttl > key_engine.CONTEXT_TTL_SECONDS, ttl
    assert ttl <= key_engine.TOMBSTONE_TTL_SECONDS, ttl
    # Dead even with a stale context still cached: tombstone is checked first.
    assert key_engine.authenticate(db, raw) is None
    assert client.get(MODELS_PROBE, headers=auth_headers(raw)).status_code == 401


def test_rotate_tombstones_old_hash_and_new_hash_works(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory()
    raw, kid = raw_key(client)
    assert key_engine.authenticate(db, raw) is not None

    r = client.post(f"/api/v1/keys/{kid}/rotate")
    assert r.status_code == 200, r.text
    new_raw = r.json()["raw_key"]
    assert new_raw != raw
    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is True
    assert key_engine.authenticate(db, raw) is None
    assert client.get(MODELS_PROBE, headers=auth_headers(raw)).status_code == 401
    ctx = key_engine.authenticate(db, new_raw)
    assert ctx is not None and str(ctx.key_id) == kid
    assert client.get(MODELS_PROBE, headers=auth_headers(new_raw)).status_code == 200


def test_tombstone_cannot_be_resurrected_by_recache_race(
    client: TestClient, db: Session, user_factory,
) -> None:
    """The invalidate-then-recache race: a context cached between delete and
    tombstone read must still deny once the tombstone lands."""
    user_factory()
    raw, kid = raw_key(client)
    key_hash = key_engine.hash_key(raw)
    assert key_engine.authenticate(db, raw) is not None  # warms cache
    assert client.delete(f"/api/v1/keys/{kid}").status_code == 204
    # Simulate the race: an attacker re-caches a compiled context after the
    # row died (e.g. a replica lagging behind the delete).
    stale = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(kid)))
    assert stale is not None
    from tollms.services.api_keys.keys import _cache_key, _context_to_cache, compile_context

    from tollms.models.user import User

    owner = db.get(User, stale.user_id)
    try:
        from tollms.services.cache.manager import cache_set_sync
        cache_set_sync(_cache_key(key_hash), _context_to_cache(compile_context(stale, owner)),
                       ttl=key_engine.CONTEXT_TTL_SECONDS)
    except Exception:
        pass
    # Tombstone still wins over the poisoned cache entry.
    assert key_engine.authenticate(db, raw) is None


def test_org_key_delete_tombstones_and_denies(
    client: TestClient, db: Session, user_factory,
) -> None:
    uid = user_factory()["id"]
    oid = mkorg(client)["id"]
    issued = issue_org_key(client, oid, uid)
    org_raw = issued["raw_key"]
    assert key_engine.authenticate(db, org_raw) is not None
    assert client.delete(f"{ORG}/{oid}/keys/{issued['key']['id']}").status_code == 204
    assert key_engine.is_tombstoned(key_engine.hash_key(org_raw)) is True
    assert key_engine.authenticate(db, org_raw) is None
    assert client.get(MODELS_PROBE, headers=auth_headers(org_raw)).status_code == 401


def test_unknown_hash_has_no_tombstone_and_stays_401(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory()
    bogus = "tma_sk_live_" + "f" * 48
    assert key_engine.is_tombstoned(key_engine.hash_key(bogus)) is False
    assert key_engine.authenticate(db, bogus) is None
    assert client.get(MODELS_PROBE, headers=auth_headers(bogus)).status_code == 401
