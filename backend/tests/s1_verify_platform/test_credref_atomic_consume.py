"""AUTHZ-002: credential-ref consume must be atomic (server-side GETDEL).

`consume_credential_ref` was get-then-delete: concurrent redeemers could all
read the binding before any delete landed, so one single-use ref handed out
material N times (measured 21/24 winners on live Valkey with independent
connections). The fix consumes via `CacheManager.getdel` — native GETDEL, or
an atomic Lua GET+DEL where the client lacks it — so exactly one redeemer
wins. Sequential single-use + 60s TTL semantics are unchanged.
"""

import asyncio
import threading
import uuid

import pytest
from redis.asyncio import Redis

from tollms.api.keys.internal import (
    CREDENTIAL_REF_TTL_SECONDS,
    consume_credential_ref,
    credref_cache_key,
    mint_credential_ref,
)
from tollms.core.config import get_settings
from tollms.services.cache.manager import CacheManager, get_manager

N_RACERS = 24


def _redis_kwargs() -> dict:
    s = get_settings()
    return {
        "host": s.valkey_host, "port": s.valkey_port, "db": s.valkey_db,
        "decode_responses": True,
    }


def _mint(provider_id=None, request_id="authz-002") -> str:
    async def _go():
        return await mint_credential_ref(
            provider_id or uuid.uuid4(), request_id=request_id,
        )

    ref, _ = asyncio.run(_go())
    return ref


def test_sequential_single_use_and_ttl_preserved() -> None:
    """Sequential contract unchanged: redeem once, second consume is None,
    unknown refs are None, TTL is 60s."""
    import datetime

    async def _go():
        manager = get_manager()
        pid = uuid.uuid4()
        ref, expires_at = await mint_credential_ref(pid, request_id="seq")
        assert ref.startswith("vault:s3-cred:")
        assert (expires_at - datetime.datetime.now(datetime.timezone.utc)).total_seconds() <= CREDENTIAL_REF_TTL_SECONDS
        ttl = await manager.ttl(credref_cache_key(ref))
        assert ttl is not None and 0 < ttl <= CREDENTIAL_REF_TTL_SECONDS
        first = await consume_credential_ref(ref)
        assert first is not None and first.get("provider_id") == str(pid)
        assert await consume_credential_ref(ref) is None  # burned
        assert await consume_credential_ref("vault:s3-cred:" + "0" * 32) is None
        assert await manager.get(credref_cache_key(ref)) is None  # key gone

    asyncio.run(_go())


def test_concurrent_consume_exactly_one_winner() -> None:
    """AUTHZ-002 regression: N independent connections redeem at once —
    exactly one wins, the rest see None (never material twice)."""
    ref = _mint()

    async def _mint_check():
        assert await get_manager().get(credref_cache_key(ref)) is not None

    asyncio.run(_mint_check())
    barrier = threading.Barrier(N_RACERS)
    results: list = []
    errors: list = []

    def _worker() -> None:
        async def _go():
            # Own client per racer: separate connections, like separate
            # gateway/runtime workers (a shared pool would serialize us).
            client = Redis(**_redis_kwargs())
            try:
                barrier.wait(timeout=10)
                return await consume_credential_ref(
                    ref, manager=CacheManager(client),
                )
            finally:
                await client.aclose()

        try:
            results.append(asyncio.run(_go()))
        except Exception as exc:  # barrier break / redis error fails loudly
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(N_RACERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    winners = [r for r in results if r is not None]
    assert len(winners) == 1, f"{len(winners)}/{N_RACERS} redeemers won"
    assert all(r.get("provider_id") for r in winners)

    async def _gone():
        assert await get_manager().get(credref_cache_key(ref)) is None

    asyncio.run(_gone())


def test_consume_burns_non_dict_binding() -> None:
    """Corrupt (non-dict) bindings are burned, not left live — and map to
    None, same as the old get-then-delete did."""

    async def _go():
        manager = get_manager()
        key = credref_cache_key("vault:s3-cred:" + "f" * 32)
        assert await manager.set(key, "not-a-dict", ttl=60)
        assert await consume_credential_ref("vault:s3-cred:" + "f" * 32) is None
        assert await manager.get(key) is None  # burned, not left live

    asyncio.run(_go())


def test_consume_store_unavailable_fail_closed() -> None:
    """Valkey down => consume degrades to None (redeem denied), never raises
    and never hands out material."""

    async def _go():
        dead = Redis(host="127.0.0.1", port=1, decode_responses=True,
                     socket_connect_timeout=1, socket_timeout=1)
        try:
            assert await consume_credential_ref(
                "vault:s3-cred:" + "0" * 32, manager=CacheManager(dead),
            ) is None
        finally:
            await dead.aclose()

    asyncio.run(_go())


@pytest.mark.parametrize("missing", [None, ""])
def test_consume_empty_ref_is_none(missing) -> None:
    assert asyncio.run(consume_credential_ref(missing or "vault:s3-cred:")) is None
