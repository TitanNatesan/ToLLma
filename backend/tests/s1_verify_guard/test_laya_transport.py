"""S1 guardrail verify: laya transport failure semantics (services/guardrails/laya.py).

FUN-GRD-004: laya is a signal, never a gate — transport failure must RAISE
so the policy failure_action (not laya) decides the outcome, while
deterministic signals still enforce on the same text. The refused-port
target (127.0.0.1:9, discard) fails fast with ConnectError: no network,
no live sidecar, hermetic.

The live-sidecar assertions (reachable + model_version pin) are BLOCKED
here with evidence: from the host test process the `laya` hostname does
not resolve (ConnectError / Name or service not known) while the sidecar
itself is healthy at 127.0.0.1:8001.
"""

import uuid

import httpx
import pytest
from sqlalchemy.orm import Session

from tollms.models.guardrail import GuardrailPolicy, GuardrailRule
from tollms.services.guardrails import evaluation as ev
from tollms.services.guardrails import laya as laya_engine


def _policy(db: Session, uid: uuid.UUID, name: str, **kw) -> GuardrailPolicy:
    kw.setdefault("enforcement", "block")
    kw.setdefault("stage", "both")
    kw.setdefault("is_enabled", True)
    kw.setdefault("failure_action", "allow")
    policy = GuardrailPolicy(name=name, user_id=uid, **kw)
    db.add(policy)
    db.commit()
    return policy


async def _refused_evaluate(text: str, categories=None, timeout_ms=None) -> dict:
    async with httpx.AsyncClient(timeout=2.0) as client:
        await client.post("http://127.0.0.1:9/evaluate",
                          json={"text": text, "categories": categories or []})
    raise AssertionError("unreachable")


def test_laya_evaluate_raises_on_transport_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Laya never swallows transport failure into a fake allow: the caller
    (failure_action) must see the exception. Refused discard port fails fast."""
    monkeypatch.setattr(laya_engine, "laya_url", lambda: "http://127.0.0.1:9")
    with pytest.raises(Exception):
        import asyncio

        asyncio.run(laya_engine.evaluate("hello", ["pii"], timeout_ms=2000))


def test_laya_down_deterministic_still_enforces(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Laya ConnectError + secret text: deterministic signal still blocks
    even though the laya leg failed open (failure_action == allow)."""
    from tollms.models.guardrail import GuardrailEvaluatorConfig

    async def _down(text: str, categories=None, timeout_ms=None) -> dict:
        raise httpx.ConnectError("laya down")

    monkeypatch.setattr(laya_engine, "evaluate", _down)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "LayaDownDet")
    db.add(GuardrailRule(policy_id=policy.id, category="secret_leakage",
                         severity="high"))
    db.add(GuardrailEvaluatorConfig(policy_id=policy.id, evaluator_type="laya"))
    db.commit()
    import asyncio

    result = asyncio.run(ev.evaluate_policy(
        db, policy, "leak sk-abcdefgh12345678 now", stage="pre", ctx={}))
    # Deterministic-only signal: verdict rank stays allow, positive rides
    # the block floor to blocked.
    assert result["verdict"] == "allow", result
    assert result["positive"] is True, result
    assert ev.effective_action(policy, result) == "blocked"


def test_laya_down_clean_text_fails_open_with_failure_kind(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Laya down + clean text + failure_action == allow: allowed, but the
    failure is recorded (fallback_continued audit), never silent."""
    from tollms.models.guardrail import GuardrailEvaluatorConfig

    async def _down(text: str, categories=None, timeout_ms=None) -> dict:
        raise httpx.ConnectError("laya down")

    monkeypatch.setattr(laya_engine, "evaluate", _down)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    policy = _policy(db, uid, "LayaDownOpen", enforcement="warn")
    db.add(GuardrailEvaluatorConfig(policy_id=policy.id, evaluator_type="laya"))
    db.commit()
    import asyncio

    result = asyncio.run(ev.evaluate_policy(
        db, policy, "calm totally benign text", stage="pre", ctx={}))
    assert result["failure_kind"] == "ConnectError", result
    assert ev.effective_action(policy, result) == "fallback_continued"


def test_live_laya_reachable_and_model_pin() -> None:
    """BLOCKED-with-evidence: needs the live laya sidecar reachable under
    the `laya` hostname, which does not resolve from the host test process
    (httpx.ConnectError: Name or service not known) even though the sidecar
    is healthy (GET 127.0.0.1:8001/health -> model_version laya-td-1.0.0).
    Covered in-container by test_guardrails_engines.py
    ::test_laya_health_proxy_and_evaluate."""
    pytest.skip(
        "BLOCKED-with-evidence: live laya unreachable from host "
        "(ConnectError: Name or service not known for http://laya:8001); "
        "sidecar healthy at 127.0.0.1:8001 (model_version laya-td-1.0.0)."
    )
