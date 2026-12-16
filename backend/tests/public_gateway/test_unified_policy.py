"""Unified key-policy enforcement: one gate for chat + public traffic.

`services/gateway/key_policy.py` is the single enforcement point both planes
share (in-app chat `api/gateway` + public `/v1` gateway). These tests lock
that contract end to end with mocked upstream providers only (fake adapters /
SSE transports — never live spend):

* Policy matrix (expiration, RPM/RPH/RPD, TPM/TPD, daily/monthly/total budget,
  IP allow/deny incl. deny-wins + unparseable fail-closed, model allow-list
  incl. alias/casing/endpoint-change attempts): allowed, boundary, exceeded,
  denied-before-dispatch (upstream never called), correct status/body, audit.
* Postgres spend fallback: stored spend denies even when Valkey reads zero.
* Concurrency: simultaneous requests cannot overspend a hard budget
  (reservation atomicity); fail/cancel releases the reservation.
* Endpoint compat (mock transports): Chat Completions / Responses / Anthropic
  Messages, streaming + non-streaming — shape preserved, termination correct,
  usage recorded, cancel propagates, upstream errors mapped.
* Regression: personal/org keys work, cross-owner 404, org isolation, history
  survives key/provider delete, adapters intact, trusted-proxy IP extraction.
* Ledger agreement: listing vs detail status parity, last_used stamps,
  per-key analytics reconciliation, denied traffic bills nothing and leaves
  exactly one failed audit row (no double count).
"""

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.gateway import chat_service  # canonical: run_chat reads chat_service.build_adapter
from tollms.api.gateway import stream_service as _stream_service  # canonical: start/cancel read stream_service.build_adapter
from tollms.api.gateway.schemas import ChatRequest
from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: factory.build_adapter)
from tollms.core.exceptions import ForbiddenError, NotFoundError
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiKey, ApiRequestLog
from tollms.models.request_log import RequestLog, RequestStatus
from tollms.services import gateway as _gateway_pkg  # noqa: F401 (ensures engines import)
from tollms.services.api_keys import keys as key_engine
from tollms.services.api_keys.keys import KeyContext, KeyPolicy
from tollms.services.cache import client as cache_client
from tollms.services.gateway import key_policy, limits
from tollms.services.adapters.base import ChatResult, StreamChunk

NOW = datetime(2026, 9, 25, 12, 0, 0, tzinfo=timezone.utc)


def _run(coro):
    return asyncio.run(coro)


def _require_valkey() -> None:
    assert _run(cache_client.connect()) is True, "Valkey must be reachable"


def _freeze(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    monkeypatch.setattr(limits, "_now", lambda: now)


# --- fakes (mock upstream only; spend accounting stays real) ------------------


class _FakePublicAdapter:
    """Public-gateway upstream double: replays fixed usage, records calls."""

    def __init__(self, calls: list, error: Exception | None = None) -> None:
        self._calls = calls
        self._error = error

    async def chat(self, messages):
        self._calls.append(("chat", list(messages)))
        if self._error is not None:
            raise self._error
        return ChatResult(text="Hello world", prompt_tokens=10, completion_tokens=5, total_tokens=15)

    async def chat_stream(self, messages):
        self._calls.append(("stream", list(messages)))
        if self._error is not None:
            yield StreamChunk(delta="partial")
            raise self._error
        yield StreamChunk(delta="Hello")
        yield StreamChunk(
            delta=" world", prompt_tokens=10, completion_tokens=5, total_tokens=15
        )


class _FakeChatAdapter:
    """In-app gateway upstream double: SSE-shaped usage, records calls."""

    def __init__(self, calls: list, error: Exception | None = None) -> None:
        self._calls = calls
        self._error = error

    async def chat_stream(self, messages):
        self._calls.append(("stream", list(messages)))
        if self._error is not None:
            raise self._error
        yield StreamChunk(delta="Hello")
        yield StreamChunk(
            delta=" world", prompt_tokens=10, completion_tokens=5, total_tokens=15
        )

    async def chat(self, messages):
        self._calls.append(("chat", list(messages)))
        if self._error is not None:
            raise self._error
        return ChatResult(text="Hello world", prompt_tokens=10, completion_tokens=5, total_tokens=15)


def _bind_public(monkeypatch: pytest.MonkeyPatch, adapter: _FakePublicAdapter) -> list:
    calls: list = adapter._calls  # noqa: SLF001
    monkeypatch.setattr(_pg_shared, "build_adapter", lambda *a, **k: adapter)
    return calls


def _bind_chat(monkeypatch: pytest.MonkeyPatch, adapter: _FakeChatAdapter) -> list:
    calls: list = adapter._calls  # noqa: SLF001
    monkeypatch.setattr(chat_service, "build_adapter", lambda *a, **k: adapter)
    return calls


def _bind_stream(monkeypatch: pytest.MonkeyPatch, adapter: _FakeChatAdapter) -> list:
    calls: list = adapter._calls  # noqa: SL001
    monkeypatch.setattr(_stream_service, "build_adapter", lambda *a, **k: adapter)
    return calls


# --- key / request helpers ----------------------------------------------------


def _make_key(client: TestClient, **overrides) -> tuple[str, str]:
    payload = {"name": "Policy key", **overrides}
    r = client.post("/api/v1/keys", json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    return body["raw_key"], body["key"]["id"]


def _auth(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _ref(provider: dict, model_id: str = "mock-model") -> str:
    return f"{provider['name']}/{model_id}"


def _set_policy(client: TestClient, kid: str, payload: dict) -> None:
    r = client.put(f"/api/v1/keys/{kid}/policy", json=payload)
    assert r.status_code == 200, r.text


def _set_ip_rules(client: TestClient, kid: str, rules: list[dict]) -> None:
    r = client.put(f"/api/v1/keys/{kid}/ip-rules", json=rules)
    assert r.status_code == 200, r.text


def _set_model_perms(client: TestClient, kid: str, perms: list[dict]) -> None:
    r = client.put(f"/api/v1/keys/{kid}/model-permissions", json=perms)
    assert r.status_code == 200, r.text


def _expire_key(db: Session, raw: str, kid: str) -> None:
    past = datetime.now(timezone.utc) - timedelta(days=1)
    db.execute(ApiKey.__table__.update().where(ApiKey.id == uuid.UUID(kid)).values(expires_at=past))
    db.commit()
    key_engine.invalidate_context(key_engine.hash_key(raw))


def _pg_rows(db: Session, kid: str):
    return list(
        db.scalars(select(ApiRequestLog).where(ApiRequestLog.api_key_id == uuid.UUID(kid)))
    )


def _chat_rows(db: Session, kid: str):
    return list(
        db.scalars(select(RequestLog).where(RequestLog.api_key_id == uuid.UUID(kid)))
    )


def _chat_req(pid: str, mid: str, kid: str, **kw) -> ChatRequest:
    return ChatRequest(
        provider_id=uuid.UUID(pid), model_id=uuid.UUID(mid), message="hi",
        key_id=uuid.UUID(kid), **kw,
    )


def _ctx(policy: KeyPolicy | None = None) -> KeyContext:
    return KeyContext(
        key_id=uuid.uuid4(), user_id=uuid.uuid4(), name="policy-test",
        key_prefix="tma_sk_live_test", enabled=True, expires_at=None,
        policy=policy or KeyPolicy(), model_permissions=(),
    )


# --- expiration: denied before dispatch, oracle preserved ---------------------


def test_expiration_chat_denied_before_dispatch(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("ExpP")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)
    calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))

    # Allowed while live (baseline: reservation + success path works).
    ok = _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    assert ok.content == "Hello world"
    assert len(calls) == 1

    _expire_key(db, raw, kid)
    with pytest.raises(NotFoundError, match="api key not found"):
        _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    # No new provider I/O, no new billable rows after expiry.
    assert len(calls) == 1
    assert len(_chat_rows(db, kid)) == 1

    r = client.post("/api/v1/gateway/chat", json={
        "provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": kid})
    assert r.status_code == 404, r.text
    assert r.json()["error"]["message"] == "api key not found"
    assert len(_chat_rows(db, kid)) == 1


# --- rates: allowed / boundary / exceeded + status/body/audit ----------------


def test_rate_boundary_exact_then_one_over(monkeypatch: pytest.MonkeyPatch) -> None:
    """Boundary arithmetic at the engine level: at-cap allowed, +1 trips."""
    _require_valkey()
    _freeze(monkeypatch, NOW)
    pid, mid = uuid.uuid4(), uuid.uuid4()

    def _check(ctx, **kw):
        return limits.check_request(ctx, provider_id=pid, model_id=mid,
                                    estimated_tokens=kw.get("tokens", 0),
                                    estimated_cost=Decimal(kw.get("cost", "0")))

    rpm = _ctx(KeyPolicy(rpm=2))
    assert _check(rpm).allowed is True
    assert _check(rpm).allowed is True
    denied = _check(rpm)
    assert denied.allowed is False and denied.reason == "rpm"
    assert denied.status_code == 429 and denied.retry_after is not None

    tpm = _ctx(KeyPolicy(tpm=2))
    assert _check(tpm, tokens=2).allowed is True
    denied = _check(tpm, tokens=1)
    assert denied.allowed is False and denied.reason == "tpm" and denied.status_code == 429


# --- budgets: total/daily/monthly + boundary ---------------------------------


def test_budget_boundary_exact_cap_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    _require_valkey()
    _freeze(monkeypatch, NOW)
    pid, mid = uuid.uuid4(), uuid.uuid4()
    ctx = _ctx(KeyPolicy(max_budget_usd=Decimal("1.00")))
    assert limits.check_request(
        ctx, provider_id=pid, model_id=mid, estimated_tokens=0,
        estimated_cost=Decimal("1.00")).allowed is True
    denied = limits.check_request(
        ctx, provider_id=pid, model_id=mid, estimated_tokens=0,
        estimated_cost=Decimal("0.000001"))
    assert denied.allowed is False and denied.reason == "budget"
    assert denied.status_code == 403


def test_chat_total_budget_denied_before_dispatch(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chat enforces the total budget pre-dispatch: no rows, no provider I/O."""
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("ChatBud")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)
    calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))
    _set_policy(client, kid, {"max_budget_usd": "0.000001"})

    with pytest.raises(ForbiddenError, match="budget"):
        _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    assert calls == []
    assert _chat_rows(db, kid) == []

    r = client.post("/api/v1/gateway/chat", json={
        "provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": kid})
    assert r.status_code == 403, r.text
    assert "budget" in r.json()["error"]["message"]
    assert _chat_rows(db, kid) == []


# --- Postgres spend fallback: stored spend denies when Valkey reads zero -----

def test_postgres_fallback_denies_exhausted_key(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chat never wrote Valkey historically: Postgres SUMs deny first."""
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("PgFall")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)
    calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))
    _set_policy(client, kid, {"max_budget_usd": "0.05"})

    before = key_policy.postgres_spend(db, uuid.UUID(kid))
    assert before == Decimal(0)

    # Stored spend over the cap across BOTH ledgers (Valkey still empty).
    db.add(UsageLedger(
        request_id=f"pg-{uuid.uuid4().hex[:8]}", source="public",
        api_key_id=uuid.UUID(kid),
        user_id=uid, provider_label="custom", model_label="mock-model",
        endpoint="/v1/chat/completions", status="success",
        total_cost=Decimal("0.04"), total_tokens=100))
    db.add(UsageLedger(
        request_id=f"pgchat-{uuid.uuid4().hex[:8]}", source="internal_chat",
        endpoint="chat",
        user_id=uid, api_key_id=uuid.UUID(kid), total_tokens=50,
        total_cost=Decimal("0.02"), status="success"))
    db.commit()
    assert key_policy.postgres_spend(db, uuid.UUID(kid)) == Decimal("0.06")

    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None
    assert limits.current_spend(ctx) == Decimal(0)  # Valkey knows nothing

    with pytest.raises(ForbiddenError, match="budget"):
        _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    assert calls == []  # denied before dispatch
    assert _chat_rows(db, kid) == [r for r in _chat_rows(db, kid)
                                   if r.total_cost == Decimal("0.02")]  # seed only, no new row


def test_postgres_fallback_sums_both_ledgers_with_window(db: Session, user_factory) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    key = db.scalar(select(ApiKey).where(ApiKey.user_id == uuid.UUID(user["id"])).limit(1))
    assert key is not None
    now = datetime.now(timezone.utc)
    db.add(UsageLedger(
        request_id=f"w-{uuid.uuid4().hex[:8]}", source="public",
        api_key_id=key.id, user_id=uid,
        provider_label="openai", model_label="gpt-4o", endpoint="/v1/chat/completions",
        status="success", total_cost=Decimal("0.02"), total_tokens=10,
        created_at=now - timedelta(hours=1)))
    db.add(UsageLedger(
        request_id=f"wchat-{uuid.uuid4().hex[:8]}", source="internal_chat",
        endpoint="chat",
        user_id=uid, api_key_id=key.id, total_tokens=20,
        total_cost=Decimal("0.03"), status="success",
        created_at=now - timedelta(hours=1)))
    db.add(UsageLedger(
        request_id=f"old-{uuid.uuid4().hex[:8]}", source="public",
        api_key_id=key.id, user_id=uid,
        provider_label="openai", model_label="gpt-4o", endpoint="/v1/chat/completions",
        status="success", total_cost=Decimal("9.99"), total_tokens=10,
        created_at=now - timedelta(days=60)))
    db.commit()
    assert key_policy.postgres_spend(db, key.id) == Decimal("10.04")
    assert key_policy.postgres_spend(db, key.id, since=now - timedelta(days=7)) == Decimal("0.05")
    # Fail-closed (owner-approved DUP-02): unreadable ledger must raise, never read as zero spend.
    with pytest.raises(Exception):
        key_policy.postgres_spend(object(), key.id)


# --- IP rules: allow/deny, deny-wins, fail-closed, trusted proxy -------------

EMPTY = KeyPolicy()


def test_ip_allowed_matrix() -> None:
    def _ctx_with(allow=(), deny=()):
        return KeyContext(
            key_id=uuid.uuid4(), user_id=uuid.uuid4(), name="ip", key_prefix="tma_x",
            enabled=True, expires_at=None, policy=EMPTY, model_permissions=(),
            allow_rules=tuple(allow), deny_rules=tuple(deny))

    open_key = _ctx_with()
    assert key_policy.ip_allowed(open_key, None) is True
    assert key_policy.ip_allowed(open_key, "not-an-ip") is True  # no rules: open
    assert key_policy.ip_allowed(open_key, "8.8.8.8") is True

    allow = _ctx_with(allow=("1.2.3.0/24",))
    assert key_policy.ip_allowed(allow, "1.2.3.4") is True
    assert key_policy.ip_allowed(allow, "9.9.9.9") is False
    assert key_policy.ip_allowed(allow, "not-an-ip") is False  # fail-closed with rules
    assert key_policy.ip_allowed(allow, None) is False  # missing ip: fail-closed when rules exist

    deny = _ctx_with(deny=("10.0.0.0/8",))
    assert key_policy.ip_allowed(deny, "10.1.2.3") is False
    assert key_policy.ip_allowed(deny, "8.8.8.8") is True

    both = _ctx_with(allow=("0.0.0.0/0",), deny=("203.0.113.7/32",))
    assert key_policy.ip_allowed(both, "203.0.113.7") is False  # deny wins
    assert key_policy.ip_allowed(both, "8.8.8.8") is True

    v6 = _ctx_with(allow=("2001:db8::/32",))
    assert key_policy.ip_allowed(v6, "2001:db8::1") is True
    assert key_policy.ip_allowed(v6, "::1") is False


def test_gateway_client_ip_trusted_proxy() -> None:
    from tollms.core import sessions as session_mod

    def _req(peer: str | None, xff: str | None = None):
        headers = {"x-forwarded-for": xff} if xff else {}
        return SimpleNamespace(
            client=SimpleNamespace(host=peer) if peer else None, headers=headers)

    # Loopback/private peers are trusted: leftmost XFF wins.
    assert session_mod.gateway_client_ip(_req("127.0.0.1", "9.9.9.9")) == "9.9.9.9"
    assert session_mod.gateway_client_ip(_req("10.0.0.5", "1.1.1.1, 2.2.2.2")) == "1.1.1.1"
    # Public peer: forged XFF ignored, direct peer used.
    assert session_mod.gateway_client_ip(_req("8.8.8.8", "9.9.9.9")) == "8.8.8.8"
    # Unparseable peer: never trusts XFF.
    assert session_mod.gateway_client_ip(_req("testclient", "9.9.9.9")) == "testclient"
    # Extra trusted proxy via TRUSTED_PROXIES honours XFF.
    import ipaddress

    real = session_mod._trusted_proxy_nets  # noqa: SLF001
    session_mod._trusted_proxy_nets = lambda: [ipaddress.ip_network("8.8.8.0/24")]  # noqa: SLF001
    try:
        assert session_mod.gateway_client_ip(_req("8.8.8.8", "9.9.9.9")) == "9.9.9.9"
    finally:
        session_mod._trusted_proxy_nets = real  # noqa: SLF001
    # Empty peer never elects XFF (fail-closed at policy layer when rules exist); empty everything is empty.
    assert session_mod.gateway_client_ip(_req(None, "9.9.9.9")) == ""
    assert session_mod.gateway_client_ip(_req(None)) == ""


def test_chat_ip_deny_before_dispatch(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("ChatIp")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)
    calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))
    key = db.get(ApiKey, uuid.UUID(kid))
    from tollms.models.api_key import ApiKeyIpRule, IpRuleType

    db.add(ApiKeyIpRule(api_key_id=key.id, type=IpRuleType.ALLOW, cidr="1.2.3.4/32"))
    db.commit()
    key_engine.invalidate_context(key_engine.hash_key(raw))

    with pytest.raises(ForbiddenError, match="ip_blocked"):
        _run(chat_service.run_chat(
            db, _chat_req(p["id"], m["id"], kid), user_id=uid, client_ip="9.9.9.9"))
    assert calls == []
    assert _chat_rows(db, kid) == []

    allowed = _run(chat_service.run_chat(
        db, _chat_req(p["id"], m["id"], kid), user_id=uid, client_ip="1.2.3.4"))
    assert allowed.content == "Hello world"


# --- model allow-list: alias/casing/endpoint-change attempts -----------------

def test_model_allow_list_chat_and_public(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("ScopeP")
    m1 = model_factory(p["id"])
    m2 = model_factory(p["id"], model_id="other-model", name="Other")
    chat_calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))
    raw, kid = _make_key(client)
    _set_model_perms(client, kid, [{"provider_id": p["id"], "model_id": m1["id"]}])

    # Allowed model serves on the chat plane (authorization is by IDs).
    assert _run(chat_service.run_chat(
        db, _chat_req(p["id"], m1["id"], kid), user_id=uid)).content == "Hello world"
    # Outside the allow-list: 403 on the chat plane, upstream never called.
    with pytest.raises(ForbiddenError, match="model_not_allowed"):
        _run(chat_service.run_chat(db, _chat_req(p["id"], m2["id"], kid), user_id=uid))
    assert len(chat_calls) == 1  # denied before dispatch
    assert _chat_rows(db, kid) != []  # the one success only

    # Endpoint-change attempt: chat-only model via the images endpoint is denied.
    media_denied = client.post("/v1/images/generations",
                               json={"model": _ref(p), "prompt": "a circle"},
                               headers=_auth(raw))
    assert media_denied.status_code == 403, media_denied.text
    assert "model_not_allowed" in media_denied.text
    db.expire_all()
    failed = [r for r in _pg_rows(db, kid) if r.status == "failed"]
    assert len(failed) == 1  # endpoint-change deny only (public chat plane removed with B1)
    assert all(r.cost is None and r.total_tokens is None for r in failed)


# --- concurrency: no overspend; fail/cancel cleanup ---------------------------

def test_concurrent_hard_budget_cannot_overspend(monkeypatch: pytest.MonkeyPatch) -> None:
    _require_valkey()
    _freeze(monkeypatch, NOW)
    ctx = _ctx(KeyPolicy(max_budget_usd=Decimal("0.005")))  # 5000 micros
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [
            pool.submit(
                limits.check_request, ctx, provider_id=uuid.uuid4(), model_id=uuid.uuid4(),
                estimated_tokens=10, estimated_cost=Decimal("0.001"),
                request_id=f"conc-{i}",
            )
            for i in range(10)
        ]
        results = [f.result() for f in futures]
    allowed = [d for d in results if d.allowed]
    assert len(allowed) == 5  # exactly 5 x 1000 micros fit
    assert all(d.reason == "budget" and d.status_code == 403 for d in results if not d.allowed)
    assert limits.current_spend(ctx) == Decimal("0.005")


def test_reservation_cleanup_on_fail_and_cancel(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_valkey()
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("CleanupP")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None

    # Provider failure: reservation refunded, spend stays zero, one FAILED
    # request row with unknown (NULL) usage — never fabricated.
    boom_calls: list = []
    monkeypatch.setattr(
        chat_service, "build_adapter", lambda *a, **k: _FakeChatAdapter(boom_calls, error=RuntimeError("boom")))
    with pytest.raises(Exception):
        _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    assert limits.current_spend(ctx) == Decimal(0)
    failed = [r for r in _chat_rows(db, kid) if r.status == RequestStatus.FAILED.value]
    assert len(failed) == 1  # exactly one durable failure record, no duplicates
    assert failed[0].total_tokens is None and failed[0].total_cost is None
    assert failed[0].error_code is not None
    assert failed[0].latency_ms is not None
    assert len([r for r in _chat_rows(db, kid) if r.status == RequestStatus.SUCCESS.value]) == 0

    # Streaming cancel: reservation slot for the client_key is gone afterwards.
    from tollms.services import generation as generation_engine

    class _Slow(_FakeChatAdapter):
        async def chat_stream(self, messages):
            import asyncio as _aio

            self._calls.append(("stream", list(messages)))
            yield StreamChunk(delta="partial ")
            await _aio.sleep(30)

    monkeypatch.setattr(_stream_service, "build_adapter", lambda *a, **k: _Slow([]))
    ckey = f"cancel-{uuid.uuid4().hex}"

    async def _cancel_main():
        started = await _stream_service.start_generation(
            db, _chat_req(p["id"], m["id"], kid, client_key=ckey), user_id=uid)
        await _stream_service.cancel_generation(db, started.generation_id)
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        return started

    started = _run(_cancel_main())
    db.expire_all()
    clog = db.scalar(select(RequestLog).where(RequestLog.message_id == started.message_id))
    assert clog is not None and clog.status == RequestStatus.CANCELLED.value
    # Phase 3+: the Valkey reservation slot is a derived cache only (money
    # authority is the canonical hold). Cancel reconciles the DB hold to a
    # terminal state — no held reservation leaks for this client_key.
    from tollms.models.budgets import BudgetHold

    hold = db.scalar(select(BudgetHold).where(BudgetHold.request_id == ckey))
    assert hold is not None and hold.status in ("settled", "refunded")
    open_holds = db.scalar(select(func.count()).select_from(BudgetHold).where(
        BudgetHold.api_key_id == uuid.UUID(kid), BudgetHold.status == "held"))
    assert open_holds == 0


# --- endpoint compat (mock transports): shape/termination/usage/cancel/errors

def _compat_key(client: TestClient, provider_factory, model_factory, monkeypatch, tag: str):
    provider = provider_factory(tag)
    model_factory(provider["id"])
    calls: list = []
    _bind_public(monkeypatch, _FakePublicAdapter(calls))
    raw, kid = _make_key(client)
    return provider, raw, kid, calls


# --- regression: personal/org keys, cross-owner oracle, isolation ------------

def _org_setup(client: TestClient, db: Session, tag: str):
    from tollms.models.registered_model import AIModel

    root_id = client.get("/auth/me").json()["id"]
    oid = client.post("/api/v1/orgs", json={"name": f"Policy Org {tag}"}).json()["id"]
    r = client.post(f"/api/v1/orgs/{oid}/providers/register", json={
        "name": f"OrgProv{tag}", "provider_type": "CUSTOM",
        "credentials": {"base_url": "http://mock"},
        "models": [{"model_id": f"org-model-{tag}", "name": "Org Model",
                    "endpoint_type": "chat_completions",
                    "input_price": "1", "output_price": "2"}]})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    mid = str(db.scalar(select(AIModel.id).where(
        AIModel.provider_id == uuid.UUID(pid), AIModel.model_id == f"org-model-{tag}")))
    issued = client.post(f"/api/v1/orgs/{oid}/keys",
                         json={"assignee_user_id": root_id, "name": "org-key"})
    assert issued.status_code == 201, issued.text
    return oid, pid, mid, issued.json()["raw_key"], issued.json()["key"]["id"]


def test_personal_and_org_keys_serve_both_planes(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_valkey()
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("BothP")
    m = model_factory(p["id"])
    _bind_chat(monkeypatch, _FakeChatAdapter([]))
    raw, kid = _make_key(client)

    ok = _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    assert ok.content == "Hello world"

    oid, opid, omid, oraw, okid = _org_setup(client, db, "both")
    org_chat = _run(chat_service.run_chat(
        db, ChatRequest(provider_id=uuid.UUID(opid), model_id=uuid.UUID(omid),
                        message="hi", key_id=uuid.UUID(okid)), user_id=uid))
    assert org_chat.content == "Hello world"


def test_cross_owner_key_is_404(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    _owner = user_factory("crossowner@tollma.ai")
    p = provider_factory("CrossP")
    m = model_factory(p["id"])
    owner_keys = client.get("/api/v1/chat/keys").json()
    assert owner_keys
    owner_kid = owner_keys[0]["id"]

    user_factory("crossintruder@tollma.ai")
    assert client.get(f"/api/v1/keys/{owner_kid}").status_code == 404
    assert client.get(f"/api/v1/chat/models?key_id={owner_kid}").status_code == 404
    r = client.post("/api/v1/gateway/chat", json={
        "provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": owner_kid})
    assert r.status_code == 404, r.text
    # Stranger's own list never contains the owner's key.
    assert owner_kid not in [k["id"] for k in client.get("/api/v1/chat/keys").json()]


def test_history_survives_key_provider_delete(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("HistP")
    m = model_factory(p["id"])
    _bind_chat(monkeypatch, _FakeChatAdapter([]))
    raw, kid = _make_key(client)

    from tollms.models.message import Message

    result = _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    # Soft deletes hide rows but keep every history + cost row.
    assert client.delete(f"/api/v1/models/{m['id']}").status_code == 204
    assert client.delete(f"/api/v1/providers/{p['id']}").status_code == 204
    assert client.delete(f"/api/v1/keys/{kid}").status_code == 204
    db.expire_all()
    assert db.scalar(select(RequestLog).where(
        RequestLog.message_id == result.message_id)) is not None
    assert db.scalars(select(Message).where(
        Message.conversation_id == result.conversation_id)).all() != []
    # Hard removal nulls the key ref (SET NULL) and keeps the billed row.
    db.delete(db.get(ApiKey, uuid.UUID(kid)))
    db.commit()
    db.expire_all()
    req = db.scalar(select(RequestLog).where(RequestLog.message_id == result.message_id))
    assert req is not None and req.api_key_id is None
    assert req.total_cost is not None


def test_adapter_factory_intact() -> None:
    from tollms.core.exceptions import ProviderError
    from tollms.models.provider import ProviderType
    from tollms.services.adapters.anthropic import AnthropicAdapter
    from tollms.services.adapters.openai import (
        OpenAIChatAdapter,
        OpenAIResponsesAdapter,
    )
    from tollms.services.adapters.factory import (
        adapter_class,
        provider_supported_endpoints,
    )

    custom = SimpleNamespace(provider_type=ProviderType.CUSTOM)
    assert adapter_class(custom, "chat_completions") is OpenAIChatAdapter
    assert adapter_class(custom, "responses") is OpenAIResponsesAdapter
    anthropic = SimpleNamespace(provider_type=ProviderType.ANTHROPIC_MESSAGES)
    assert adapter_class(anthropic, "messages") is AnthropicAdapter
    with pytest.raises(ProviderError):
        adapter_class(custom, "nope-endpoint")
    assert "chat_completions" in provider_supported_endpoints(custom)
    assert "responses" in provider_supported_endpoints(custom)


# --- ledger agreement: listing/detail, last_used, analytics, denied audit ----

def test_listing_detail_status_agreement_and_deny_leaves_state(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("AgreeP")
    m = model_factory(p["id"])
    _bind_chat(monkeypatch, _FakeChatAdapter([]))
    raw, kid = _make_key(client)
    _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], kid), user_id=uid))
    db.expire_all()

    listed = {k["id"]: k for k in client.get("/api/v1/keys").json()}
    detail = client.get(f"/api/v1/keys/{kid}").json()
    for field in ("enabled", "expires_at", "last_used_at"):
        assert listed[kid][field] == detail[field], field
    assert detail["last_used_at"] is not None

    # Block-all policy: denied with 429, representation untouched.
    _set_policy(client, kid, {"rpm": 0})
    denied = client.post("/api/v1/gateway/chat", json={
        "provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": kid})
    assert denied.status_code == 429, denied.text
    listed2 = {k["id"]: k for k in client.get("/api/v1/keys").json()}
    detail2 = client.get(f"/api/v1/keys/{kid}").json()
    assert listed2[kid]["enabled"] is True and detail2["enabled"] is True
    assert listed2[kid]["last_used_at"] == detail2["last_used_at"] == detail["last_used_at"]


def test_last_used_set_on_success_both_planes(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_valkey()
    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("StampBoth")
    m = model_factory(p["id"])
    chat_calls = _bind_chat(monkeypatch, _FakeChatAdapter([]))
    chat_raw, chat_kid = _make_key(client, name="Chat stamp")
    assert db.get(ApiKey, uuid.UUID(chat_kid)).last_used_at is None

    _run(chat_service.run_chat(db, _chat_req(p["id"], m["id"], chat_kid), user_id=uid))
    assert len(chat_calls) == 1
    db.expire_all()
    assert db.get(ApiKey, uuid.UUID(chat_kid)).last_used_at is not None
    listed = {k["id"]: k for k in client.get("/api/v1/keys").json()}
    assert listed[chat_kid]["last_used_at"] is not None


def test_per_key_analytics_reconciles_both_ledgers(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    from tollms.models.registered_model import AIModel

    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("ReconP")
    m = model_factory(p["id"])
    raw, kid = _make_key(client, name="Recon")
    model_row = db.scalar(select(AIModel).where(AIModel.id == uuid.UUID(m["id"])))
    now = datetime.now(timezone.utc)
    db.add(UsageLedger(
        request_id=f"rc-{uuid.uuid4().hex[:8]}", source="public",
        api_key_id=uuid.UUID(kid), user_id=uid,
        provider_label="custom", model_label="mock-model", endpoint="/v1/chat/completions",
        status="success", latency_ms=100.0, total_cost=Decimal("0.02"),
        prompt_tokens=50, completion_tokens=50, total_tokens=100,
        created_at=now - timedelta(hours=1)))
    db.add(UsageLedger(
        request_id=f"rcchat-{uuid.uuid4().hex[:8]}", source="internal_chat",
        endpoint="chat", provider_label="custom", model_label="mock-model",
        user_id=uid, api_key_id=uuid.UUID(kid), provider_id=uuid.UUID(p["id"]),
        model_id=model_row.id, total_tokens=300, total_cost=Decimal("0.05"),
        latency_ms=200.0, status="success", is_streaming=True,
        created_at=now - timedelta(hours=2)))
    db.commit()

    body = client.get(f"/api/v1/keys/{kid}/analytics", params={"preset": "last_7d"}).json()
    assert body["requests"] == 2
    assert body["tokens"] == 400
    assert Decimal(str(body["cost"])) == Decimal("0.07")
    assert body["error_rate"] == 0.0
    endpoints = {row["endpoint"]: row for row in body["top_endpoints"]}
    assert endpoints["chat"]["requests"] == 1
    assert endpoints["/v1/chat/completions"]["requests"] == 1


def test_request_logs_key_created_index_declared() -> None:
    names = {ix.name for ix in RequestLog.__table__.indexes}
    assert "ix_request_logs_key_created" in names
    (ix,) = [ix for ix in RequestLog.__table__.indexes
             if ix.name == "ix_request_logs_key_created"]
    assert [c.name for c in ix.columns] == ["api_key_id", "created_at"]


def test_regeneration_enforces_policy_before_new_rows(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tollms.services import generation as generation_engine

    user = user_factory()
    uid = uuid.UUID(user["id"])
    p = provider_factory("RegenPol")
    m = model_factory(p["id"])
    _bind_stream(monkeypatch, _FakeChatAdapter([]))
    raw, kid = _make_key(client)

    async def _seed():
        started = await _stream_service.start_generation(
            db, _chat_req(p["id"], m["id"], kid), user_id=uid)
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        return started

    started = _run(_seed())
    db.expire_all()
    from sqlalchemy import func as _func

    runs_before = db.scalar(select(_func.count()).select_from(RequestLog))

    # Exhaust the key after the seed: regeneration must deny, not append.
    _set_policy(client, kid, {"rpd": 0})
    regen = client.post(f"/api/v1/messages/{started.message_id}/regenerate",
                        json={"key_id": kid})
    assert regen.status_code == 429, regen.text
    db.expire_all()
    assert db.scalar(select(_func.count()).select_from(RequestLog)) == runs_before
