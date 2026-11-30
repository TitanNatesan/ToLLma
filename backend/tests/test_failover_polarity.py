"""DUP-02 fail-closed polarity: every dependency outage must deny, never allow.

Owner-approved fail-closed baseline (source shapes verified by grep; graphify
index stale — limitation recorded, no graph results used):

* PG spend snapshot down -> raise/deny, never Decimal(0)-allow; deny
  None-allow removed (key_policy.py:140 postgres_spend, :162 postgres_deny,
  :211 _deny_over_postgres).
* Billing ledger failure on success -> 503 DATABASE_ERROR + 0/0 refund +
  idem-fail, never success-with-warning (service.py:379 _log_request with
  require_persisted, :1282 _execute_chat, :1406 _execute_media,
  :1637 _stream_chat ledger-before-Valkey).
* Promptlog stays fail-open; Valkey reservation stays fail-open; guardrail
  conditional (block-policy fail-closed / allow-policy fail-open) unchanged.

Five scenarios, monkeypatch + in-process only (never a prod outage).
"""
import asyncio
import time
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: factory.build_adapter/limits.record_usage/workspace.find_model/platform.log)
from tollms.api.public_gateway import service
from tollms.api.public_gateway import execution as pg_execution  # PY-02 split 3: finalize lookup home
from tollms.core.exceptions import (
    AuthenticationError,
    ErrorCode,
    ForbiddenError,
    ServiceUnavailableError,
)
from tollms.services.api_keys.keys import KeyContext, KeyPolicy
from tollms.services.gateway import key_policy, limits
from tollms.services.gateway.costing import CostBreakdown, UsageTokens
from tollms.services.guardrails import enforcement
from tollms.services.guardrails import resolution as resolution_engine


def _ctx(**kw) -> KeyContext:
    kw.setdefault("policy", KeyPolicy())
    return KeyContext(
        key_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        name="polarity",
        key_prefix="sk_pol",
        enabled=True,
        expires_at=None,
        **kw,
    )


def _provider_model():
    provider = SimpleNamespace(id=uuid.uuid4(), provider_type=SimpleNamespace(value="CUSTOM"))
    model = SimpleNamespace(id=uuid.uuid4(), model_id="mock-model")
    return provider, model


# --- scenario 1: snapshot (PG spend) down -> deny, reservation unleaked ------


def test_snapshot_outage_denies_and_reserves_nothing(monkeypatch):
    """PG spend raise -> postgres_deny denies; enforce denies before Valkey."""
    ctx = _ctx(policy=KeyPolicy(max_budget_usd=Decimal("10"), budget_reset_days=30))
    provider, model = _provider_model()

    def _pg_down(db, key_id, *, since=None):
        raise RuntimeError("snapshot pg down")

    monkeypatch.setattr(key_policy, "postgres_spend", _pg_down)

    def _must_not_reserve(*a, **k):
        raise AssertionError("Valkey check_request must not run after a snapshot deny")

    monkeypatch.setattr(key_policy.limits, "check_request", _must_not_reserve)

    denial = key_policy.postgres_deny(None, ctx, Decimal("1"))
    assert denial is not None and denial[0] == "budget"  # never None-allow

    with pytest.raises(ForbiddenError):
        key_policy.enforce_chat_policy(
            None, ctx, provider, model, 0, Decimal("1"), "r1", None, None,
        )


# --- scenario 2: ledger down on success -> 503 + 0/0 refund + idem-fail ------


def test_ledger_outage_fails_closed_with_refund_and_idem_fail(monkeypatch):
    """Ledger raise -> ServiceUnavailableError 503 DATABASE_ERROR, never success."""
    from tollms.services.reliability import idempotency as idem_store
    from tollms.services.clients import provider_runtime as provider_runtime_client
    from tollms.services.clients import workspace as workspace_client

    ctx = _ctx()
    provider, model = _provider_model()
    meta = service.ClientMeta(request_id="r-ledger", ip_address=None, user_agent=None)
    unified = SimpleNamespace(
        endpoint="chat_completions", model_identifier="mock-model",
        stream=False, tools=None, tool_choice=None,
    )

    class _Adapter:
        async def chat_stream(self, messages, tools=None, tool_choice=None):
            raise AssertionError("non-streaming path must not stream")

    prepared = service._Prepared(
        ctx=ctx, meta=meta, unified=unified, provider=provider, model=model,
        adapter=_Adapter(), messages=[], history_text="hi", started=time.monotonic(),
    )
    prepared.org_cap = None
    prepared.idem = SimpleNamespace(redis_key="idem-ledger-1", fingerprint="fp")

    def _ledger_down(db, entry):
        raise RuntimeError("billing ledger down")

    monkeypatch.setattr(_pg_shared, "log_request", _ledger_down)
    monkeypatch.setattr(_pg_shared, "find_for_model", lambda *a, **k: None)
    monkeypatch.setattr(
        _pg_shared, "finalize",  # moved home, identical object (tollms.services.gateway.costing.finalize)
        lambda *a, **k: (
            UsageTokens(prompt=1, completion=1), 2,
            CostBreakdown(total_cost=Decimal("0.000002")), False, None, True,
        ),
    )

    async def _chat_ok(*a, **k):
        return SimpleNamespace(text="hello", tool_calls=[], finish_reason="stop")

    monkeypatch.setattr(provider_runtime_client, "chat", _chat_ok)
    monkeypatch.setattr(workspace_client, "enqueue_promptlog", lambda *a, **k: None)

    async def _no_revalidation(*a, **k):
        return None

    monkeypatch.setattr(_pg_shared, "request_revalidation", _no_revalidation)

    usage_calls: list = []
    idem_fails: list = []

    def _capture_usage(ctx_, *, tokens, cost, provider_id, model_id,
                       request_id=None, org_max_spend_usd=None):
        usage_calls.append((tokens, cost))

    async def _capture_fail(redis_key):
        idem_fails.append(redis_key)

    monkeypatch.setattr(_pg_shared, "record_usage", _capture_usage)
    monkeypatch.setattr(idem_store, "fail", _capture_fail)

    with pytest.raises(ServiceUnavailableError) as exc_info:
        asyncio.run(service._execute_chat(None, prepared))

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == ErrorCode.DATABASE_ERROR
    assert usage_calls == [(0, Decimal(0))]  # true 0/0 refund, reservation intact
    assert idem_fails == ["idem-ledger-1"]  # retry executes fresh, never replays


# --- scenario 3: guardrail evaluator down -> block 403 vs allow + fallback ---


def _evaluator_down(monkeypatch, failure_action: str):
    def _boom(fresh, *a, **k):
        raise RuntimeError("evaluator down")

    monkeypatch.setattr(enforcement, "check_pre", _boom)
    fake_policy = SimpleNamespace(
        enforcement="block", failure_action=failure_action, stage="pre",
        severity="high", name="p1", log_triggers=False,
    )
    monkeypatch.setattr(
        resolution_engine, "resolve_applicable",
        lambda *a, **k: SimpleNamespace(applied=[fake_policy]),
    )


def test_guardrail_evaluator_outage_block_policy_denies(monkeypatch):
    """failure_action=block + bridge death -> ForbiddenError (403)."""
    _evaluator_down(monkeypatch, "block")
    with pytest.raises(ForbiddenError, match="guardrail_blocked"):
        enforcement.check_pre_sync(None, user_id=uuid.uuid4(), source="external")


def test_guardrail_evaluator_outage_allow_policy_allows(monkeypatch):
    """failure_action=allow + bridge death -> None (allow + fallback)."""
    _evaluator_down(monkeypatch, "allow")
    assert enforcement.check_pre_sync(None, user_id=uuid.uuid4(), source="external") is None


# --- scenario 4: key-context down -> deny (never allow) -----------------------


class _BoomDB:
    def scalar(self, *a, **k):
        raise RuntimeError("pg down")

    def get(self, *a, **k):
        raise RuntimeError("pg down")


def test_key_context_outage_denies_never_allows(monkeypatch):
    """PG down -> authenticate raises / None; api_key_required 401-or-raise."""
    from tollms.services.api_keys import keys as keys_engine

    result = None
    try:
        result = keys_engine.authenticate(_BoomDB(), "sk-raw")
    except Exception:
        result = None
    assert result is None  # never a KeyContext on outage

    # in-app plane: chat_key_context propagates the outage (deny, never ctx).
    with pytest.raises(Exception):
        key_policy.chat_key_context(_BoomDB(), SimpleNamespace(user_id=uuid.uuid4()))

    # public plane: unknown key -> 401; outage inside authenticate -> deny.
    req = SimpleNamespace(headers={"authorization": "Bearer sk-abc", "x-api-key": None})
    monkeypatch.setattr(service, "authenticate", lambda db, raw: None)
    with pytest.raises(AuthenticationError):
        service.api_key_required(req, _BoomDB())

    def _auth_down(db, raw):
        raise RuntimeError("pg down")

    monkeypatch.setattr(service, "authenticate", _auth_down)
    with pytest.raises(Exception):
        service.api_key_required(req, _BoomDB())


# --- scenario 5: Valkey counters down -> allow + warning (fail-open) ----------


def test_valkey_outage_allows_with_warning(monkeypatch):
    """Cache down -> check_request allowed=True; record_usage never raises."""
    ctx = _ctx(policy=KeyPolicy(
        rpm=1, max_budget_usd=Decimal("10"), budget_reset_days=30,
    ))
    provider, model = _provider_model()

    def _valkey_down():
        raise RuntimeError("valkey down")

    monkeypatch.setattr(limits, "get_manager", _valkey_down)

    decision = limits.check_request(
        ctx, provider_id=provider.id, model_id=model.id,
        estimated_tokens=100, estimated_cost=Decimal("5"), request_id="r5",
    )
    assert decision.allowed is True  # fail-open preserved

    limits.record_usage(
        ctx, tokens=5, cost=Decimal("0.000001"),
        provider_id=provider.id, model_id=model.id, request_id="r5",
    )  # must not raise
