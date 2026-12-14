"""Key tombstone race suite (REQ-P0-04): revocation always wins over cached context.

The compiled-context cache lives 30s (`CONTEXT_TTL_SECONDS`); revocation
(delete/rotate) writes a tombstone living 90s (`TOMBSTONE_TTL_SECONDS`) that
`keys.authenticate` checks BEFORE the cache. These tests pin the race
semantics at the HTTP layer:

* revoke-during-cached-context -> 401 within TTL (no stale-context window);
* tombstone beats even a poisoned (re-cached) context;
* tombstone TTL strictly outlives the context TTL;
* the Postgres soft-delete stays authoritative after the tombstone expires;
* disabled keys are 403 (context returned), never 401, and write no tombstone.

Companion coverage (not duplicated here): rotation races + owner-state 403s
in `keys/test_api_keys.py`; org-key tombstones + recache race in
`s1_verify_authz/test_authz_tombstone_ttl.py`.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.services.api_keys import keys as key_engine


def _create(client: TestClient, **overrides) -> dict:
    payload = {"name": "Race key", **overrides}
    response = client.post("/api/v1/keys", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _tombstone_key(raw: str) -> str:
    return key_engine._tombstone_key(key_engine.hash_key(raw))  # noqa: SLF001


def _valkey_ttl(key: str) -> int | None:
    from tollms.services.cache.manager import call_sync_strict, get_manager

    return call_sync_strict(get_manager().ttl(key))


def test_revoke_during_cached_context_denies_within_ttl(
    client: TestClient, db: Session, user_factory,
) -> None:
    """A key revoked while its context is cached must 401 immediately, not after 30s."""
    user_factory()
    created = _create(client, name="Doomed cache")
    raw, key_id = created["raw_key"], created["key"]["id"]
    assert key_engine.authenticate(db, raw) is not None  # warms the 30s context cache
    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204

    # Within the context TTL: tombstone wins, repeatedly (no flap back).
    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is True
    for _ in range(3):
        assert key_engine.authenticate(db, raw) is None


def test_tombstone_wins_over_poisoned_recached_context(
    client: TestClient, db: Session, user_factory,
) -> None:
    """A pre-revocation context re-cached after delete must stay dead."""
    from tollms.services.cache.manager import cache_get_sync, cache_set_sync

    user_factory()
    created = _create(client, name="Poison race")
    raw, key_id = created["raw_key"], created["key"]["id"]
    key_hash = key_engine.hash_key(raw)
    assert key_engine.authenticate(db, raw) is not None
    stale = cache_get_sync(key_engine._cache_key(key_hash))  # noqa: SLF001
    assert isinstance(stale, dict)

    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204

    # Race: the pre-delete context reappears after invalidation.
    assert cache_set_sync(key_engine._cache_key(key_hash), stale,  # noqa: SLF001
                          ttl=key_engine.CONTEXT_TTL_SECONDS) is True
    assert key_engine.authenticate(db, raw) is None


def test_tombstone_ttl_outlives_context_cache_ttl(
    client: TestClient, db: Session, user_factory,
) -> None:
    """The tombstone must outlive any stale context, but stay bounded."""
    user_factory()
    created = _create(client, name="TTL order")
    raw, key_id = created["raw_key"], created["key"]["id"]
    assert key_engine.authenticate(db, raw) is not None  # warm context cache

    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204

    tomb_ttl = _valkey_ttl(_tombstone_key(raw))
    assert tomb_ttl is not None, "tombstone must exist in Valkey after delete"
    assert tomb_ttl > key_engine.CONTEXT_TTL_SECONDS, tomb_ttl
    assert tomb_ttl <= key_engine.TOMBSTONE_TTL_SECONDS, tomb_ttl


def test_soft_delete_denies_after_tombstone_expiry(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Defense in depth: once the tombstone TTL lapses, Postgres still denies."""
    from tollms.services.cache.manager import cache_delete_sync

    user_factory()
    created = _create(client, name="Post-expiry")
    raw, key_id = created["raw_key"], created["key"]["id"]
    assert key_engine.authenticate(db, raw) is not None

    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204
    assert key_engine.authenticate(db, raw) is None

    # Simulate tombstone TTL expiry (90s) without waiting: drop only the marker.
    cache_delete_sync(_tombstone_key(raw))
    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is False

    # The soft-deleted row is filtered in Postgres: still 401, never resurrected.
    assert key_engine.authenticate(db, raw) is None


def test_disabled_key_is_403_and_writes_no_tombstone(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Disabling is not revocation: context returned, gate maps to 403, no tombstone."""
    user_factory()
    created = _create(client, name="Disabled")
    raw, key_id = created["raw_key"], created["key"]["id"]
    assert key_engine.authenticate(db, raw) is not None

    assert client.patch(f"/api/v1/keys/{key_id}", json={"enabled": False}).status_code == 200

    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is False
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None and ctx.enabled is False


def test_reenabled_key_recovers_without_tombstone(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Disable/re-enable round-trips through invalidation: 200 -> 403 -> 200."""
    user_factory()
    created = _create(client, name="Flapping")
    raw, key_id = created["raw_key"], created["key"]["id"]
    assert client.patch(f"/api/v1/keys/{key_id}", json={"enabled": False}).status_code == 200

    assert client.patch(f"/api/v1/keys/{key_id}", json={"enabled": True}).status_code == 200
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None and ctx.enabled is True
    assert key_engine.is_tombstoned(key_engine.hash_key(raw)) is False


def test_tombstone_read_failure_fails_closed_despite_poisoned_cache(
    client: TestClient, db: Session, user_factory, monkeypatch,
) -> None:
    """Fault injection: a tombstone read that raises must deny, never serve poison.

    `_is_tombstoned` surfaces a failed read as None (indeterminate) and
    `authenticate` denies on None (keys.py:409-413). Old behaviour swallowed
    the transport failure to None-as-absent and fell through to the cached
    context, so a revoked-then-recached (poisoned) context was served.
    """
    from tollms.services.cache.manager import cache_get_sync, cache_set_sync, get_manager

    user_factory()
    created = _create(client, name="Tombstone fault")
    raw, key_id = created["raw_key"], created["key"]["id"]
    key_hash = key_engine.hash_key(raw)
    assert key_engine.authenticate(db, raw) is not None
    stale = cache_get_sync(key_engine._cache_key(key_hash))  # noqa: SLF001
    assert isinstance(stale, dict)

    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204

    # Re-cache the pre-delete context: this is what old code would serve.
    assert cache_set_sync(key_engine._cache_key(key_hash), stale,  # noqa: SLF001
                          ttl=key_engine.CONTEXT_TTL_SECONDS) is True
    tomb_key = _tombstone_key(raw)

    manager = get_manager()
    orig_resolved = manager.resolved_client

    class _PoisonedClient:
        """Raw client that raises ONLY for the tombstone key; delegates else."""

        def __init__(self, real) -> None:
            self._real = real

        async def get(self, key, *args, **kwargs):
            if key == tomb_key:
                raise ConnectionError("injected tombstone read failure")
            return await self._real.get(key, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    async def _resolved_poisoned():
        real = await orig_resolved()
        return None if real is None else _PoisonedClient(real)

    monkeypatch.setattr(manager, "resolved_client", _resolved_poisoned)
    assert key_engine.is_tombstoned(key_hash) is None  # indeterminate, not absent
    assert key_engine.authenticate(db, raw) is None  # fail-closed, poison never served
