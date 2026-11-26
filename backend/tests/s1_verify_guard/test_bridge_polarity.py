"""S1 guardrail verify: sync-bridge death polarity (enforcement._bridge_fail_closed).

Evaluator-level failures (slow/refused) are covered in test_audit_guardrails;
these pin the *bridge* layer: the worker thread itself dying must fail
closed ONLY for blocking pre policies with failure_action == block, and
fail open everywhere else — with a bridge_timeout audit row for the
fail-closed set that opts into logging.
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from tollms.core.exceptions import ForbiddenError
from tollms.models.guardrail import GuardrailPolicy, GuardrailTrigger
from tollms.services.guardrails import enforcement as enf


def _dead_bridge(factory, db, timeout_s):
    raise TimeoutError("worker dead")


def _policy(db: Session, uid: uuid.UUID, name: str, **kw) -> GuardrailPolicy:
    kw.setdefault("stage", "both")
    kw.setdefault("is_enabled", True)
    policy = GuardrailPolicy(name=name, user_id=uid, **kw)
    db.add(policy)
    db.commit()
    return policy


def _kw(uid: uuid.UUID, **kw) -> dict:
    base = {"user_id": uid, "org_id": None, "provider_id": None,
            "model_id": None, "api_key_id": None, "source": "internal",
            "endpoint": "chat", "request_id": "r-bridge",
            "generation_id": None}
    base.update(kw)
    return base


def _rows(db: Session, name: str):
    return [r for r in db.query(GuardrailTrigger)
            .order_by(GuardrailTrigger.created_at).all()
            if r.request_id == f"r-bridge-{name}"]


def test_bridge_death_fail_closed_block_block(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enf, "_run_isolated", _dead_bridge)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "BridgeClosed", enforcement="block", failure_action="block")
    with pytest.raises(ForbiddenError):
        enf.check_pre_sync(db, text="hello", **_kw(uid, request_id="r-bridge-closed"))
    rows = _rows(db, "closed")
    assert len(rows) == 1
    assert rows[0].failure_kind == "bridge_timeout"
    assert rows[0].action == "blocked"
    assert rows[0].input_excerpt is None and rows[0].output_excerpt is None


def test_bridge_death_fail_open_when_failure_action_allow(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block enforcement but failure_action == allow: fail-open, no raise."""
    monkeypatch.setattr(enf, "_run_isolated", _dead_bridge)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "BridgeOpen", enforcement="block", failure_action="allow")
    assert enf.check_pre_sync(
        db, text="hello", **_kw(uid, request_id="r-bridge-open")) is None


def test_bridge_death_warn_never_raises_even_with_failure_action_block(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enf, "_run_isolated", _dead_bridge)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "BridgeWarn", enforcement="warn", failure_action="block")
    assert enf.check_pre_sync(
        db, text="hello", **_kw(uid, request_id="r-bridge-warn")) is None
    assert _rows(db, "warn") == []


def test_bridge_death_post_policy_excluded_from_pre_fail_closed(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enf, "_run_isolated", _dead_bridge)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "BridgePost", enforcement="block",
            failure_action="block", stage="post")
    assert enf.check_pre_sync(
        db, text="hello", **_kw(uid, request_id="r-bridge-post")) is None
    assert _rows(db, "post") == []


def test_bridge_death_fail_closed_without_logging_writes_no_row(
    db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enf, "_run_isolated", _dead_bridge)
    user = user_factory()
    uid = uuid.UUID(user["id"])
    _policy(db, uid, "BridgeQuiet", enforcement="block",
            failure_action="block", log_triggers=False)
    with pytest.raises(ForbiddenError):
        enf.check_pre_sync(db, text="hello", **_kw(uid, request_id="r-bridge-quiet"))
    assert _rows(db, "quiet") == []
