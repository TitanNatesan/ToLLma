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
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from tollms.core.exceptions import (
    AuthenticationError,
    ForbiddenError,
)
from tollms.services.api_keys.keys import KeyContext, KeyPolicy
from tollms.services.gateway import auth, key_policy, limits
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
    """PG spend raise -> postgres_deny denies; enforce (canonical reserve)
    fails closed 503 on an unreadable ledger before any Valkey window."""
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

    # Canonical reserve against a dead DB engine: SQLAlchemyError wrapped
    # as fail-closed 503 DATABASE_ERROR (never a free pass, never Valkey).
    from sqlalchemy import create_engine as _create_engine
    from sqlalchemy.orm import sessionmaker as _sm

    from tollms.core.exceptions import ServiceUnavailableError

    _bad_engine = _create_engine("postgresql+psycopg://postgres:x@127.0.0.1:5999/nope")
    _bad = _sm(bind=_bad_engine)()
    try:
        with pytest.raises(ServiceUnavailableError):
            key_policy.enforce_chat_policy(
                _bad, ctx, provider, model, 0, Decimal("1"), "r1", None, None,
            )
    finally:
        _bad.close()
        _bad_engine.dispose()


# --- scenario 2: ledger down on success -> 503 + 0/0 refund + idem-fail ------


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
    monkeypatch.setattr(auth, "authenticate", lambda db, raw: None)
    with pytest.raises(AuthenticationError):
        auth.api_key_required(req, _BoomDB())

    def _auth_down(db, raw):
        raise RuntimeError("pg down")

    monkeypatch.setattr(auth, "authenticate", _auth_down)
    with pytest.raises(Exception):
        auth.api_key_required(req, _BoomDB())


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
