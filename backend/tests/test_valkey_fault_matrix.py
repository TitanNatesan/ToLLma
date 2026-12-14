"""N-02 Valkey fault-injection matrix (Wave 4 money-path + seams).

Fills the OPEN cells only. Baseline (do NOT duplicate — covered elsewhere):
* disabled-cache manager / outage-allow / timeout-allow / poison-counter /
  loss+recovery ratelimit -> tests/test_cache.py, tests/test_audit_ratelimit.py
* refused-session / limit / idempotency -> tests/test_audit_ratelimit.py,
  tests/test_live_sec_reliability_org.py::test_valkey_outage_documented_behavior
* outbox streams-down / replay / poison -> tests/s1_outbox/test_outbox.py
  (test_relay_never_raises, test_unpublished_survive_restart)
* credref store-down + 24-racer -> tests/s1_verify_platform/test_credref_atomic_consume.py
* scheduler None-store -> suite-wide pytest guard (scheduler never starts)
* fail-open/closed polarity pins -> tests/test_failover_polarity.py

Cells below use unroutable/timeout clients (127.0.0.1:1, TimeoutError-raising
fakes) and the isolated TEST DB only (the ``db`` fixture). Never the live DB.
"""

import asyncio
import threading
import time
import uuid
from decimal import Decimal

import pytest
from redis.asyncio import Redis

from tollms.services.cache import locks as cache_locks
from tollms.services.cache.manager import CacheManager


def _run(coro):
    return asyncio.run(coro)


def _dead_manager() -> CacheManager:
    """Valkey-down client: unroutable port, fast refuse/timeout, never shared DB."""
    return CacheManager(redis_client=Redis(
        host="127.0.0.1", port=1, decode_responses=True,
        socket_connect_timeout=1, socket_timeout=1,
    ))


def _close(manager: CacheManager) -> None:
    client = manager._client  # noqa: SLF001 - test teardown of the injected fake
    if client is not None:
        try:
            _run(client.aclose())
        except Exception:
            pass


# --- cell 1: direct lock ops vs dead Valkey -----------------------------------


def test_lock_acquire_dead_valkey_returns_none() -> None:
    """SET NX against dead Valkey -> None (skip job), never raises."""
    dead = _dead_manager()
    try:
        orig = cache_locks.get_manager
        cache_locks.get_manager = lambda: dead  # noqa: E731
        try:
            assert _run(cache_locks.acquire("n02:dead:acquire", 60_000)) is None
        finally:
            cache_locks.get_manager = orig
    finally:
        _close(dead)


def test_lock_release_dead_valkey_returns_false() -> None:
    """Release against dead Valkey -> False, never raises."""
    dead = _dead_manager()
    try:
        orig = cache_locks.get_manager
        cache_locks.get_manager = lambda: dead  # noqa: E731
        try:
            assert _run(cache_locks.release("n02:dead:release", "token")) is False
        finally:
            cache_locks.get_manager = orig
    finally:
        _close(dead)


def test_lock_scopes_dead_valkey_skip_not_raise() -> None:
    """locked() yields False and locked_sync() yields False on dead Valkey
    (caller skips the job; scheduler path needs no scheduler here)."""
    dead = _dead_manager()
    try:
        orig = cache_locks.get_manager
        cache_locks.get_manager = lambda: dead  # noqa: E731
        try:
            async def _go() -> bool:
                async with cache_locks.locked("n02:dead:scope", 60_000) as held:
                    return held

            assert _run(_go()) is False
            with cache_locks.locked_sync("n02:dead:sync", 60_000) as held_sync:
                assert held_sync is False
        finally:
            cache_locks.get_manager = orig
    finally:
        _close(dead)


# --- cell 2: sessions read-path vs dead store (writes already covered) --------


def test_sessions_read_path_dead_store() -> None:
    """get_session->None, touch->no-raise, revoke->0, list->[] on dead store.
    (create/rotate 503 writes pinned in test_live_sec_reliability_org.py.)"""
    from tollms.core import sessions as sess

    dead = _dead_manager()
    sess.configure_session_store(dead)
    try:
        uid = uuid.uuid4()
        assert _run(sess.get_session("n02-missing")) is None
        _run(sess.touch_session("n02-missing"))  # must not raise
        assert _run(sess.revoke_all_user_sessions(uid)) == 0
        assert _run(sess.revoke_other_sessions(uid, "keep")) == 0
        assert _run(sess.list_session_records(uid)) == []
        _run(sess.destroy_session("n02-missing"))  # must not raise
    finally:
        sess.reset_session_store()
        _close(dead)


# --- cell 3: outbox bridge timeout --------------------------------------------


def test_outbox_bridge_timeout_marks_nothing_no_raise(db, monkeypatch) -> None:
    """xadd hangs 5.5s BELOW the bridge (fake resolve_client) -> the real
    call_sync 5s budget fires -> relay_batch->0, row stays unpublished, never
    raises (replays next pass). The bridge timeout itself is exercised, not
    bypassed."""
    from sqlalchemy import func, select

    from tollms.models.outbox import OutboxEvent
    from tollms.services.cache import client as cache_client_mod
    from tollms.services.outbox import relay as relay_mod
    from tollms.services.outbox.append import append_event

    append_event(db, aggregate="n02", aggregate_id="hung-1",
                 type="ledger.persisted", payload={}, request_id="n02-hung-1")
    db.commit()

    class _HangStreamClient:
        async def xadd(self, *a, **k):
            await asyncio.sleep(5.5)  # past the 5s bridge budget
            return "hung-entry-id"

    async def _hung_resolve():
        return _HangStreamClient()

    monkeypatch.setattr(cache_client_mod, "resolve_client", _hung_resolve)
    start = time.monotonic()
    assert relay_mod.relay_batch(db, relay_mod.BridgeStreamClient()) == 0
    elapsed = time.monotonic() - start
    assert elapsed >= 4.5  # the 5s bridge budget fired, not a fast failure
    left = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.published_at.is_(None)))
    assert left == 1


# --- cells 4-6: idempotency loss / recovery / concurrent outage --------------


def _idem_manager(monkeypatch: pytest.MonkeyPatch, manager: CacheManager):
    from tollms.services.reliability import idempotency as idem
    monkeypatch.setattr(idem, "get_manager", lambda: manager)
    return idem


def test_idem_loss_during_op_get_loss_yields_wait_never_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SET NX wins, then the claim-read GET is lost mid-op at the transport
    (the UNDERLYING client raises; manager.get degrades to None via its real
    catch-all) -> begin() yields Claim(status="wait"), never raises / never
    500. Patching manager.get to raise would bypass its catch-all and prove
    nothing about transport loss."""
    from fakeredis.aioredis import FakeRedis

    fake = FakeRedis(decode_responses=True)
    mgr = CacheManager(redis_client=fake)
    idem = _idem_manager(monkeypatch, mgr)
    kid, key, fp = uuid.uuid4(), f"n02-loss-{uuid.uuid4().hex}", "fp-loss"
    first = _run(idem.begin(kid, key, fp))
    assert first is not None and first.status == "execute"

    calls = {"n": 0}
    orig_get = fake.get

    async def _flaky_get(k, *a, **kk):
        if calls["n"] == 0:
            calls["n"] += 1
            raise TimeoutError("GET lost mid-op")
        return await orig_get(k, *a, **kk)

    monkeypatch.setattr(fake, "get", _flaky_get)
    dup = _run(idem.begin(kid, key, fp))  # must not raise
    assert dup is not None and dup.status == "wait"  # genuine mid-op loss path
    assert calls["n"] == 1  # flaky branch fired exactly once, not the normal path


def test_idem_recovery_claim_pre_outage_completes_post_heal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outage (None client) -> begin None; heal -> fresh claim executes,
    completes, and the duplicate replays (replay adopts post-heal)."""
    from fakeredis.aioredis import FakeRedis

    from tollms.services.reliability import idempotency as idem

    outage = CacheManager(redis_client=FakeRedis(decode_responses=True))

    async def _no_client():
        return None

    monkeypatch.setattr(outage, "resolved_client", _no_client)
    monkeypatch.setattr(idem, "get_manager", lambda: outage)
    kid, key, fp = uuid.uuid4(), f"n02-heal-{uuid.uuid4().hex}", "fp-heal"
    assert _run(idem.begin(kid, key, fp)) is None  # outage: execute, unbooked

    heal = CacheManager(redis_client=FakeRedis(decode_responses=True))
    monkeypatch.setattr(idem, "get_manager", lambda: heal)
    claim = _run(idem.begin(kid, key, fp))
    assert claim is not None and claim.status == "execute"
    _run(idem.complete(claim.redis_key, {"outcome": {"ok": True}, "fingerprint": fp}))
    replay = _run(idem.begin(kid, key, fp))
    assert replay is not None and replay.status == "replay"
    assert idem.replay_response(replay.stored).get("replayed") is True


def test_idem_concurrent_begin_dead_store_all_none_no_deadlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N threads begin() on a dead store -> all None, no raise, no deadlock."""
    from tollms.services.reliability import idempotency as idem

    dead = _dead_manager()
    monkeypatch.setattr(idem, "get_manager", lambda: dead)
    n = 8
    barrier = threading.Barrier(n)
    results: list = []
    errors: list = []

    def _worker(i: int) -> None:
        try:
            barrier.wait(timeout=10)
            results.append(_run(idem.begin(uuid.uuid4(), f"n02-cc-{i}", "fp")))
        except Exception as exc:  # noqa: BLE001 - collected, asserted empty
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    for t in threads:
        assert not t.is_alive()
    assert not errors, errors
    assert results == [None] * n
    _close(dead)


# --- cell 7: read-vs-write timeout split --------------------------------------
# NOTE: SET and GET share ONE socket_timeout knob (services/cache/client.py
# _params, lines 31-43: socket_connect_timeout=2/socket_timeout=2). There is
# NO separate read vs write timeout to split, so hang direction is injected
# with raising fakes below; the test names pin the missing knob explicitly.


class _SetHangFake:
    async def set(self, *a, **k):
        raise TimeoutError("SET hung (write path)")


class _GetHangFake:
    async def get(self, *a, **k):
        raise TimeoutError("GET hung (read path)")


def test_write_timeout_set_hang_returns_false_single_socket_timeout_knob() -> None:
    """Write-hang (SET raises TimeoutError) -> manager.set False. No separate
    write-timeout knob exists (client.py:31-43 single socket_timeout)."""
    mgr = CacheManager(redis_client=_SetHangFake())  # type: ignore[arg-type]
    assert _run(mgr.set("n02:w", {"v": 1}, ttl=60)) is False


def test_read_timeout_get_hang_returns_none_single_socket_timeout_knob() -> None:
    """Read-hang (GET raises TimeoutError) -> manager.get None. No separate
    read-timeout knob exists (client.py:31-43 single socket_timeout)."""
    mgr = CacheManager(redis_client=_GetHangFake())  # type: ignore[arg-type]
    assert _run(mgr.get("n02:r")) is None


# --- cell 8: pool DB-down split (fail-open vs fail-closed) ----------------------------


class _BoomDB:
    def scalars(self, *a, **k):
        raise RuntimeError("pg down")

    def scalar(self, *a, **k):
        raise RuntimeError("pg down")

    def execute(self, *a, **k):
        raise RuntimeError("pg down")

    def get(self, *a, **k):
        raise RuntimeError("pg down")


def test_pool_db_down_split_failopen_vs_failclosed() -> None:
    """DB-down: check_pools fail-open None (DB failure allows) vs
    check_pools_closed 503 (DB failure denies). Valkey plays no role in
    either path, so no Valkey setup is patched or claimed here."""
    from tollms.core.exceptions import ServiceUnavailableError
    from tollms.services.api_keys.keys import KeyContext, KeyPolicy
    from tollms.services.budgets import pools as pools_engine

    ctx = KeyContext(key_id=uuid.uuid4(), user_id=uuid.uuid4(), name="n02",
                     key_prefix="sk_n02", enabled=True, expires_at=None,
                     policy=KeyPolicy())
    assert pools_engine.check_pools(_BoomDB(), ctx, Decimal("1")) is None  # type: ignore[arg-type]
    with pytest.raises(ServiceUnavailableError):
        pools_engine.check_pools_closed(
            _BoomDB(), key_id=ctx.key_id, user_id=ctx.user_id,  # type: ignore[arg-type]
            estimated_cost=Decimal("1"))
