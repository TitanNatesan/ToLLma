"""Reviewer remediation regressions:

- env allowlist vars (INTERNAL_ALLOWED_SERVICES /
  PROVIDER_RUNTIME_ALLOWED_IDENTITIES) can no longer widen caller sets;
- guardrail LLM judge: malformed output raises GuardrailEvaluationError
  and the policy failure_action (not a fabricated allow) decides;
- outbox append_best_effort rejects money event types (no silent drop,
  no row) while non-money best-effort appends still work; retention
  purge deletes only rows past OUTBOX_RETENTION_DAYS;
- provider-runtime boot gate: fail fast without URL/opt-in; client
  offline() raises ConfigurationError without explicit opt-in;
- accounting request_id charset ^[A-Za-z0-9._:-]{1,128}$ on
  reserve/finalize/refund + wire schemas.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.core.config import ConfigurationError, Settings, ensure_provider_runtime_configured
from tollms.core.deps import get_db
from tollms.core.exceptions import (
    ForbiddenError,
    ValidationError,
    register_handlers,
)
from tollms.models.outbox import MONEY_TYPES, OutboxEvent
from tollms.services import accounting as acct
from tollms.services.clients import provider_runtime as pr_client
from tollms.services.outbox import append as outbox_append

TOKEN = "reviewer-fix-test-token"


def _settings_kwargs(**overrides) -> dict:
    kw = {
        "secret_key": "reviewer-test-secret",
        "jwt_secret": "reviewer-test-jwt-secret",
        "postgres_db": "reviewer_db",
        "postgres_user": "reviewer_user",
        "postgres_password": "reviewer_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }
    kw.update(overrides)
    return kw


# --- env allowlist non-widening -------------------------------------------------


def test_runtime_identity_env_cannot_widen(monkeypatch) -> None:
    from apps.runtime_app import auth as runtime_auth

    monkeypatch.setenv("PROVIDER_RUNTIME_ALLOWED_IDENTITIES", "evil-service,gateway")
    with pytest.raises(ForbiddenError):
        runtime_auth.require_service_identity("evil-service")
    with pytest.raises(ForbiddenError):
        runtime_auth.require_service_identity("gateway-evil")
    runtime_auth.require_service_identity("gateway")
    runtime_auth.require_service_identity("platform-workspace")


@pytest.fixture()
def sec_client(db: Session, monkeypatch: pytest.MonkeyPatch):
    from tollms.api.budgets.internal import internal_router as budgets_router

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    app = FastAPI()
    register_handlers(app)
    app.include_router(budgets_router)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_internal_allowed_services_env_cannot_widen(sec_client, monkeypatch) -> None:
    monkeypatch.setenv("INTERNAL_ALLOWED_SERVICES", "evil-service")
    base = {"Authorization": f"Bearer {TOKEN}"}
    params = {"scope_type": "user", "scope_id": str(uuid.uuid4())}
    r = sec_client.get("/internal/v1/spend-snapshot", params=params,
                       headers={**base, "X-Service-Name": "evil-service"})
    assert r.status_code == 403, r.text
    ok = sec_client.get("/internal/v1/spend-snapshot", params=params,
                        headers={**base, "X-Service-Name": "gateway"})
    assert ok.status_code == 200, ok.text


# --- guardrail LLM judge strict parsing ------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "not json at all",
        '{"verdict": "maybe", "confidence": 0.9}',
        '{"verdict": "allow", "confidence": 1.7}',
        '{"verdict": "allow", "confidence": "high"}',
        '{"verdict": "allow", "confidence": 0.9, "categories": "pii"}',
        '{"confidence": 0.9}',
        "[]",
    ],
)
def test_llm_judge_malformed_output_raises(raw) -> None:
    from tollms.services.guardrails.llm import GuardrailEvaluationError, _parse

    with pytest.raises(GuardrailEvaluationError):
        _parse(raw, 1.0)


def test_llm_judge_valid_output_parses() -> None:
    from tollms.services.guardrails.llm import _parse

    out = _parse('{"verdict": "block", "confidence": 0.8, '
                 '"categories": ["pii"], "reason": "x"}', 2.0)
    assert out["verdict"] == "block" and out["confidence"] == 0.8
    assert out["matched_categories"] == ["pii"]


def _policy_with_llm(client, user_factory, provider_factory, model_factory,
                     *, failure_action: str):
    user_factory(email=f"judge-{failure_action}-{uuid.uuid4().hex[:6]}@tollma.ai")
    provider = provider_factory(name=f"Judge{uuid.uuid4().hex[:6]}")
    model_factory(provider["id"], model_id="judge-model", name="Judge")
    r = client.post("/api/v1/guardrails", json={
        "name": f"Judge policy {failure_action}", "severity": "high",
        # enforcement=warn: floor alone never blocks, so the judge
        # failure_action (block verdict vs warn stands) is decisive.
        "enforcement": "warn", "stage": "both", "failure_action": failure_action,
        # Low-severity deterministic rule: findings alone warn, so the
        # judge failure_action is what decides block vs warn downstream.
        "rules": [{"category": "pii", "severity": "low", "config": {}}],
        "assignments": [{"scope_type": "global"}],
    })
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = client.post(f"/api/v1/guardrails/{pid}/evaluators", json={
        "evaluator_type": "llm", "provider_id": provider["id"],
        "model_ref": "judge-model", "operation": "escalate",
    })
    assert r.status_code == 201, r.text
    return pid


def test_malformed_judge_output_failure_action_governs(
    client, db, user_factory, provider_factory, model_factory, monkeypatch,
) -> None:
    """A judge that raises GuardrailEvaluationError must not fabricate an
    allow — the policy failure_action decides (block -> blocked)."""
    from tollms.models.guardrail import GuardrailPolicy
    from tollms.services.guardrails import evaluation as evaluation_engine
    from tollms.services.guardrails.llm import GuardrailEvaluationError

    async def _garbage(text, **kw):
        raise GuardrailEvaluationError("judge output is not JSON")

    monkeypatch.setattr("tollms.services.guardrails.llm.evaluate", _garbage)

    outcomes = {}
    for action in ("block", "allow"):
        pid = _policy_with_llm(client, user_factory, provider_factory,
                               model_factory, failure_action=action)
        policy = db.get(GuardrailPolicy, uuid.UUID(pid))
        result = asyncio.run(evaluation_engine.evaluate_policy(
            db, policy, "mail me at a@b.co", stage="pre", ctx={}))
        outcomes[action] = evaluation_engine.effective_action(policy, result)
    assert outcomes["block"] == "blocked"
    assert outcomes["allow"] == "warned"  # deterministic low finding stands


# --- outbox best-effort money rejection + retention purge --------------------------


@pytest.mark.parametrize("event_type", list(MONEY_TYPES))
def test_append_best_effort_rejects_money_types(db, event_type) -> None:
    before = db.scalar(select(func.count()).select_from(OutboxEvent)) or 0
    with pytest.raises(ValueError, match="cannot persist money events"):
        outbox_append.append_best_effort(db, [{
            "aggregate": "hold", "aggregate_id": "x", "type": event_type,
            "payload": {}, "request_id": f"rf-{uuid.uuid4().hex[:8]}",
        }])
    db.rollback()
    after = db.scalar(select(func.count()).select_from(OutboxEvent)) or 0
    assert after == before


def test_append_best_effort_non_money_still_works(db) -> None:
    rid = f"rf-audit-{uuid.uuid4().hex[:8]}"
    n = outbox_append.append_best_effort(db, [{
        "aggregate": "audit", "aggregate_id": "x", "type": "audit.note",
        "payload": {"k": "v"}, "request_id": rid,
    }])
    assert n == 1
    row = db.scalar(select(OutboxEvent).where(OutboxEvent.request_id == rid))
    assert row is not None and row.type == "audit.note"


def test_outbox_purge_keeps_fresh_deletes_old(db) -> None:
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=outbox_append.OUTBOX_RETENTION_DAYS + 1)
    rid_old = f"rf-old-{uuid.uuid4().hex[:8]}"
    rid_fresh = f"rf-fresh-{uuid.uuid4().hex[:8]}"
    for rid, when in ((rid_old, old), (rid_fresh, now)):
        db.add(OutboxEvent(aggregate="audit", aggregate_id="x",
                           type="ledger.persisted", payload={},
                           request_id=rid, occurred_at=when, created_at=when))
    db.commit()
    deleted = outbox_append.purge_old_events(db, now=now)
    assert deleted == 1
    db.expire_all()
    assert db.scalar(select(OutboxEvent).where(
        OutboxEvent.request_id == rid_old)) is None
    assert db.scalar(select(OutboxEvent).where(
        OutboxEvent.request_id == rid_fresh)) is not None
    assert outbox_append.purge_old_events(db, now=now) == 0


# --- provider-runtime boot gate ------------------------------------------------------


def test_boot_gate_requires_url_or_opt_in(monkeypatch) -> None:
    # conftest opts the suite into embedded mode; clear it (and any armed
    # URL) so the fail-fast branch is exercised honestly.
    monkeypatch.delenv("PROVIDER_RUNTIME_ALLOW_EMBEDDED", raising=False)
    monkeypatch.delenv("PROVIDER_RUNTIME_BASE_URL", raising=False)
    with pytest.raises(ConfigurationError):
        ensure_provider_runtime_configured(Settings(**_settings_kwargs()))
    ensure_provider_runtime_configured(Settings(
        **_settings_kwargs(provider_runtime_base_url="http://runtime:8102")))
    ensure_provider_runtime_configured(Settings(
        **_settings_kwargs(provider_runtime_allow_embedded=True)))


def test_client_offline_requires_explicit_opt_in(monkeypatch) -> None:
    monkeypatch.delenv("PROVIDER_RUNTIME_BASE_URL", raising=False)
    monkeypatch.delenv("PLATFORM_WORKSPACE_BASE_URL", raising=False)
    monkeypatch.delenv("PROVIDER_RUNTIME_ALLOW_EMBEDDED", raising=False)
    monkeypatch.setattr(
        "tollms.core.config.get_settings",
        lambda: Settings(**_settings_kwargs()))
    with pytest.raises(ConfigurationError):
        pr_client.offline()
    monkeypatch.setenv("PROVIDER_RUNTIME_ALLOW_EMBEDDED", "true")
    assert pr_client.offline() is True


# --- accounting request_id charset -----------------------------------------------------


@pytest.mark.parametrize("bad", ["", "x" * 129, "bad id!", "semi;colon", "slash/id", "quest?ion"])
def test_accounting_request_id_charset_rejected(db, user_factory, bad) -> None:
    user = user_factory(f"rf-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = uuid.UUID(user["id"])
    with pytest.raises(ValidationError):
        acct.reserve(db, request_id=bad, source="internal_chat",
                     user_id=uid, estimated_micros=1000)
    with pytest.raises(ValidationError):
        acct.finalize(db, request_id=bad, status="success", user_id=uid,
                      total_cost=Decimal("0.01"))
    with pytest.raises(ValidationError):
        acct.refund(db, request_id=bad, reason="cancel")


def test_accounting_request_id_valid_charset_accepted(db, user_factory) -> None:
    user = user_factory(f"rf-ok-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = uuid.UUID(user["id"])
    rid = "Abc_123.test:ok-" + uuid.uuid4().hex[:8]
    res = acct.reserve(db, request_id=rid, source="internal_chat",
                       user_id=uid, estimated_micros=1000)
    assert res.status == "held"
    fin = acct.finalize(db, request_id=rid, hold_id=res.hold_id, status="success",
                        user_id=uid, total_tokens=1, total_cost=Decimal("0.001"))
    assert fin.hold_status == "settled"


def test_accounting_schemas_request_id_charset() -> None:
    from tollms.api.accounting.schemas import (
        AccountingFinalizeIn,
        AccountingReserveIn,
        AccountingRefundIn,
    )

    for schema, kwargs in (
        (AccountingReserveIn, {"request_id": "bad id!"}),
        (AccountingFinalizeIn, {"request_id": "bad/id"}),
        (AccountingRefundIn, {"request_id": "x" * 129}),
    ):
        with pytest.raises(Exception):
            schema(**kwargs)
    ok = AccountingReserveIn(request_id="Abc_123.test:ok-1")
    assert ok.request_id == "Abc_123.test:ok-1"
