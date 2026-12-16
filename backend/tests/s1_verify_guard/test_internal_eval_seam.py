"""S1 guardrail verify: internal eval seam (api/evals/internal.py).

The POST /internal/v1/guardrail-eval router is not mounted in any Stage-1
app (S4 seam for later split), so the endpoint is exercised here on a
test-mounted app with the same get_db override the suite client uses.
The pure guardrail_eval() helper is covered directly via asyncio.run,
matching the existing guardrail suites' sync style.
"""

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.api.evals.internal import guardrail_eval, internal_router
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError
from tollms.models.guardrail import GuardrailEvaluatorConfig, GuardrailPolicy, GuardrailRule

SECRET = "sk-abcdefgh12345678"

# Test-only service token for the internal gate (same pattern as
# tests/s1_verify_contracts/conftest.py:35); the no/wrong/unset-token
# 401/503 polarity lives in tests/test_internal_auth_gates.py.
TEST_TOKEN = "eval-seam-pytest-token"


def _auth(headers: dict | None = None) -> dict:
    base = dict(headers or {})
    base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    base.setdefault("X-Service-Name", "gateway")
    return base


def _policy(db: Session, uid: uuid.UUID, name: str, **kw) -> GuardrailPolicy:
    kw.setdefault("enforcement", "block")
    kw.setdefault("stage", "both")
    kw.setdefault("is_enabled", True)
    policy = GuardrailPolicy(name=name, user_id=uid, **kw)
    db.add(policy)
    db.commit()
    return policy


def _rule(db: Session, policy: GuardrailPolicy, category: str) -> None:
    db.add(GuardrailRule(policy_id=policy.id, category=category, severity="high"))
    db.commit()


def _mounted(db: Session) -> TestClient:
    app = FastAPI()
    app.include_router(internal_router)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    return TestClient(app)


def test_pure_eval_block_preserves_failure_action_and_redacts(
    db: Session, user_factory,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamBlock", failure_action="block")
    _rule(db, policy, "secret_leakage")
    verdict = asyncio.run(guardrail_eval(
        db, policy_id=policy.id, text=f"leak key={SECRET}", stage="pre"))
    # Deterministic-only signal: the verdict rank stays allow (engines move
    # it); positive=True rides the enforcement floor to blocked.
    assert verdict["verdict"] == "allow"
    assert verdict["action"] == "blocked"
    assert verdict["failure_action"] == "block"
    assert verdict["policy_id"] == policy.id
    assert verdict["enforcement"] == "block"
    assert SECRET not in (verdict["input_excerpt"] or "")
    assert "[redacted-secret]" in (verdict["input_excerpt"] or "")
    assert verdict["output_excerpt"] is None
    assert len(verdict["reason"] or "") <= 500


def test_pure_eval_post_stage_excerpt_sides(
    db: Session, user_factory,
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamPost", failure_action="allow")
    verdict = asyncio.run(guardrail_eval(
        db, policy_id=policy.id, text=f"leak key={SECRET}", stage="post"))
    assert verdict["input_excerpt"] is None
    assert verdict["output_excerpt"] is not None
    assert SECRET not in (verdict["output_excerpt"] or "")


def test_pure_eval_unknown_policy_is_404(
    db: Session, user_factory,
) -> None:
    user_factory()
    with pytest.raises(NotFoundError):
        asyncio.run(guardrail_eval(
            db, policy_id=uuid.uuid4(), text="hi", stage="pre"))


def test_pure_eval_unknown_verdict_never_crashes_rank(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared-path hardening: even a garbage verdict returned past the
    _run_evaluator coercion ranks as allow (never KeyErrors into a
    failure_action=block fail-closed on garbage)."""
    from tollms.services.guardrails import evaluation as ev

    async def _garbage(etype: str, config, text: str, timeout_ms: int) -> dict:
        return {"verdict": "quarantine", "confidence": 0.99,
                "matched_categories": ["secret_leakage"], "reason": "junk"}

    monkeypatch.setattr(ev, "_run_evaluator", _garbage)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamGarbage", failure_action="block")
    _rule(db, policy, "secret_leakage")
    db.add(GuardrailEvaluatorConfig(policy_id=policy.id, evaluator_type="jev"))
    db.commit()
    verdict = asyncio.run(guardrail_eval(
        db, policy_id=policy.id, text="calm totally benign text", stage="pre"))
    assert verdict["verdict"] == "allow", verdict
    assert verdict["action"] == "allowed", verdict
    assert verdict["failure_kind"] is None, verdict


def test_pure_eval_engine_level_garbage_verdict_coerced_to_allow(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Precedence matrix seed: a misbehaving engine returning a garbage
    verdict is coerced to allow at _run_evaluator (defense in depth)."""
    from tollms.services.guardrails import laya as laya_engine

    async def _garbage_engine(text: str, categories=None,
                              timeout_ms=None) -> dict:
        return {"verdict": "quarantine", "confidence": 0.99,
                "matched_categories": ["secret_leakage"], "reason": "junk",
                "latency_ms": 1.0}

    monkeypatch.setattr(laya_engine, "evaluate", _garbage_engine)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamEngineGarbage", failure_action="block")
    _rule(db, policy, "secret_leakage")
    db.add(GuardrailEvaluatorConfig(policy_id=policy.id, evaluator_type="laya"))
    db.commit()
    verdict = asyncio.run(guardrail_eval(
        db, policy_id=policy.id, text="calm totally benign text", stage="pre"))
    assert verdict["verdict"] == "allow", verdict
    assert verdict["action"] == "allowed", verdict


def test_pure_eval_precedence_matrix_worst_wins(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """warn (laya) + block (jev) on one warn-floor policy -> blocked."""
    from tollms.services.guardrails import evaluation as ev

    async def _split(etype: str, config, text: str, timeout_ms: int) -> dict:
        if etype == "laya":
            return {"verdict": "warn", "confidence": 0.6,
                    "matched_categories": ["pii"], "reason": "maybe"}
        return {"verdict": "block", "confidence": 0.9,
                "matched_categories": ["pii"], "reason": "sure"}

    monkeypatch.setattr(ev, "_run_evaluator", _split)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamMatrix", enforcement="warn",
                     failure_action="allow")
    _rule(db, policy, "pii")
    for etype in ("laya", "jev"):
        db.add(GuardrailEvaluatorConfig(policy_id=policy.id, evaluator_type=etype))
    db.commit()
    verdict = asyncio.run(guardrail_eval(
        db, policy_id=policy.id,
        text="call 415-555-0132 now please", stage="pre"))
    assert verdict["verdict"] == "block", verdict
    assert verdict["action"] == "blocked", verdict


def test_pure_eval_unknown_enforcement_falls_back_to_warn_floor(
    db: Session, user_factory,
) -> None:
    """An enforcement value outside monitor|warn|block (e.g. legacy row)
    resolves to the warn floor, never monitor-silent nor block-loud."""
    from tollms.services.guardrails import evaluation as ev

    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamFloor")
    _rule(db, policy, "secret_leakage")
    policy.enforcement = "quarantine"
    db.commit()
    # Fail-safe: an explicit block verdict still wins even when the
    # enforcement value is unrecognized (floors raise, never lower).
    action = ev.effective_action(
        policy, {"verdict": "block", "positive": True, "confidence": 0.9})
    assert action == "blocked", action
    # Floor: a deterministic-only positive (verdict allow) on unrecognized
    # enforcement resolves to the warn floor, never monitor-silent.
    result = asyncio.run(ev.evaluate_policy(
        db, policy, f"leak key={SECRET}", stage="pre", ctx={}))
    assert result["positive"] is True, result
    assert ev.effective_action(policy, result) == "warned", result
    policy.enforcement = None  # in-memory only: column is NOT NULL
    action = ev.effective_action(
        policy, {"verdict": "allow", "positive": False, "confidence": 1.0})
    assert action == "allowed", action
    db.rollback()


def test_endpoint_requires_request_id(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tollms.core.exceptions import ValidationError

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "SeamEp")
    client = _mounted(db)
    # Bare mount has no error handlers: the endpoint's ValidationError
    # propagates instead of rendering 422 — pin the required-header rule.
    with pytest.raises(ValidationError):
        client.post("/internal/v1/guardrail-eval",
                    headers=_auth(), json={"stage": "pre", "text": "hi"})


def test_endpoint_pre_block_and_narrowed_verdict(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamEpBlock")
    _rule(db, policy, "secret_leakage")
    client = _mounted(db)
    r = client.post("/internal/v1/guardrail-eval",
                    headers=_auth({"X-Request-ID": "r-seam-1"}),
                    json={"stage": "pre", "text": f"key={SECRET}",
                          "user_id": str(uid), "policy_id": str(policy.id)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["action"] == "blocked", body
    assert body["request_id"] == "r-seam-1"
    assert len(body["verdicts"]) == 1
    assert body["verdicts"][0]["action"] == "blocked"
    assert SECRET not in (body["verdicts"][0]["input_excerpt"] or "")


def test_endpoint_pre_allow_and_bad_stage(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "SeamEpAllow")
    client = _mounted(db)
    r = client.post("/internal/v1/guardrail-eval",
                    headers=_auth({"X-Request-ID": "r-seam-2"}),
                    json={"stage": "pre", "text": "calm hello",
                          "user_id": str(uid)})
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "allowed"
    r = client.post("/internal/v1/guardrail-eval",
                    headers=_auth({"X-Request-ID": "r-seam-3"}),
                    json={"stage": "sideways", "text": "hi",
                          "user_id": str(uid)})
    assert r.status_code in (400, 422), r.text


def test_endpoint_post_records_blocked_without_raising(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "SeamEpPost")
    _rule(db, policy, "secret_leakage")
    client = _mounted(db)
    r = client.post("/internal/v1/guardrail-eval",
                    headers=_auth({"X-Request-ID": "r-seam-4"}),
                    json={"stage": "post", "text": f"leak {SECRET}",
                          "user_id": str(uid), "policy_id": str(policy.id)})
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "blocked"
