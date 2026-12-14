"""CONTRACTS cell: every platform /internal/v1 route over the real router
stack (same objects platform_app serves), hermetic DB + Valkey.

Mirrors the live-HTTP verification matrix (46 checks over real HTTP on
ephemeral ports): same routes, same status codes, same response shapes.
Network paths (runtime invoke/probe/stream, stub-backed summarize) are proven by
the live run + tests/runtime_contract, not repeated here.
"""
import hashlib
import uuid

import pytest
from sqlalchemy.orm import Session

RID = "contracts-pytest"

HEADERS = {"X-Request-ID": RID}

# Test-only service token (same value the iclient fixture puts in
# INTERNAL_SERVICE_TOKEN; never a real secret). Every open-oracle call below
# carries it; the no/wrong/unset-token 401/503 polarity is pinned by
# tests/test_internal_auth_gates.py, not here.
TEST_TOKEN = "contracts-pytest-token"


def _auth(headers: dict | None = None) -> dict:
    """Valid internal credentials. Bearer, unless the caller already carries
    a user key in Authorization (key-context GET) — then X-Internal-Token."""
    base = dict(headers or {})
    if "Authorization" in base:
        base.setdefault("X-Internal-Token", TEST_TOKEN)
    else:
        base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    return base


def _key_headers(raw: str) -> dict:
    # User key travels via X-Api-Key so Authorization stays free for the
    # internal service token injected by _auth (internal_auth.py:32-36
    # prefers an Authorization Bearer over X-Internal-Token).
    return {"X-Api-Key": raw}


def test_key_context_get_and_404_oracle(iclient, live_key):
    r = iclient.get("/internal/v1/key-context", headers=_auth(_key_headers(live_key["raw"])))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_id"] == live_key["user_id"] and body["enabled"] is True
    assert set(body) >= {"key_id", "user_id", "name", "key_prefix", "policy",
                         "model_permissions", "allow_rules", "deny_rules"}
    r = iclient.get("/internal/v1/key-context",
                     headers=_auth(_key_headers("tollma_deadbeef")))
    assert r.status_code == 404, r.text


def test_key_context_post_by_hash(iclient, live_key):
    khash = hashlib.sha256(live_key["raw"].encode()).hexdigest()
    r = iclient.post("/internal/v1/key-context", json={"key_hash": khash},
                      headers=_auth())
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == live_key["user_id"]
    r = iclient.post("/internal/v1/key-context", json={"key_hash": "zzz"},
                      headers=_auth())
    assert r.status_code == 422, r.text
    r = iclient.post("/internal/v1/key-context", json={"key_hash": "0" * 64},
                      headers=_auth())
    assert r.status_code == 200 and r.json() is None, r.text


def test_spend_snapshot_fail_open_zero(iclient, live_key):
    uid = live_key["user_id"]
    r = iclient.get("/internal/v1/spend-snapshot",
                     params={"scope_type": "user", "scope_id": uid},
                     headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["spent_micros"] == body["ledger_micros"] + body["open_holds_micros"] == 0
    r = iclient.get("/internal/v1/spend-snapshot",
                     params={"scope_type": "nope", "scope_id": uid},
                     headers=_auth())
    assert r.status_code == 422, r.text


def test_budget_reserve_settle_refund_replay(iclient, live_key):
    uid = live_key["user_id"]
    r = iclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "user", "scope_id": uid, "amount_micros": 1000000,
        "request_id": RID}, headers=_auth())
    assert r.status_code == 201, r.text
    hold = r.json()["hold_id"]
    r = iclient.post("/internal/v1/budget-settle", json={
        "hold_id": hold, "tokens": 12, "actual_cost_usd": "0.000012",
        "request_id": RID}, headers=_auth())
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text
    # DB-05 (backend/alembic/versions/db05_budget_hold_request_id.py +
    # holds.py create_hold idempotency): same request_id adopts the existing
    # hold row, never mints a second held row. The first RID already minted
    # a hold (now settled), so the second reserve MUST use a distinct
    # request_id or it would adopt the settled hold and refund would return
    # "settled" (cross-transition guard returns current row).
    rid2 = f"{RID}-second"
    r = iclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "user", "scope_id": uid, "amount_micros": 500000,
        "request_id": rid2}, headers=_auth())
    assert r.status_code == 201, r.text
    hold2 = r.json()["hold_id"]
    assert hold2 != hold  # distinct request_ids mint separately (DB-05)
    for _ in range(2):  # refund + idempotent replay
        r = iclient.post("/internal/v1/budget-refund", json={
            "hold_id": hold2, "request_id": rid2, "reason": "cancel"},
            headers=_auth())
        assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    r = iclient.post("/internal/v1/budget-settle", json={
        "hold_id": str(uuid.uuid4()), "tokens": 0, "actual_cost_usd": "0",
        "request_id": RID}, headers=_auth())
    assert r.status_code == 404, r.text


def test_provider_entry_found_and_oracle(iclient, live_provider):
    r = iclient.get("/internal/v1/provider-entry",
                     params={"provider_id": live_provider["id"]},
                     headers=_auth())
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"provider_id", "name", "provider_type", "is_active"}
    r = iclient.get("/internal/v1/provider-entry",
                     params={"provider_id": str(uuid.uuid4())},
                     headers=_auth())
    assert r.status_code == 404, r.text


def _seed_model(db: Session, provider_id: str):
    import uuid as _uuid

    from tollms.models.registered_model import AIModel, EndpointType

    m = AIModel(provider_id=_uuid.UUID(provider_id), model_id="stub-model",
                name="Stub", endpoint_type=EndpointType.CHAT_COMPLETIONS,
                primary_endpoint="chat_completions",
                supported_endpoints=["chat_completions"],
                input_price=1, output_price=2,
                context_window=2000, max_output_tokens=50)
    db.add(m)
    db.commit()
    return m


def test_model_entry_and_pricing(iclient, db: Session, live_provider):
    _seed_model(db, live_provider["id"])
    r = iclient.get("/internal/v1/model-entry",
                     params={"model_id": "stub-model", "provider_type": "OPENAI"},
                     headers=_auth(HEADERS))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model_id"] == "stub-model" and body["priced"] is True
    assert set(body) >= {"model_id", "name", "input_price", "output_price", "priced"}
    r = iclient.get("/internal/v1/model-entry", params={"model_id": "stub-model"},
                     headers=_auth())
    assert r.status_code == 422, r.text
    r = iclient.post("/internal/v1/model-entry",
                      json={"provider_type": "OPENAI", "model": "stub-model"},
                      headers=_auth(HEADERS))
    assert r.status_code == 200, r.text
    assert r.json()["pricing"]["input"] == r.json()["input_price"]
    r = iclient.get("/internal/v1/pricing-snapshot",
                     params={"model_id": "stub-model"}, headers=_auth(HEADERS))
    assert r.status_code == 200, r.text
    snap = r.json()
    assert snap["priced"] is True and snap["pricing_pin"] == "registered-model"


def _seed_message(db: Session, user_id: str, running: bool = True):
    import uuid as _uuid

    from tollms.models.conversation import Conversation
    from tollms.models.message import Message, MessageStatus, Role

    conv = Conversation(user_id=_uuid.UUID(user_id), title="contracts")
    db.add(conv)
    db.flush()
    msg = Message(conversation_id=conv.id, user_id=_uuid.UUID(user_id),
                  role=Role.ASSISTANT,
                  status=MessageStatus.RUNNING if running else MessageStatus.COMPLETED,
                  content="partial")
    db.add(msg)
    db.commit()
    return conv, msg


def test_ledger_append_three_targets_exactly_once(iclient, db: Session, live_key):
    uid = live_key["user_id"]
    rid = f"{RID}-py-{uuid.uuid4().hex[:6]}"
    hdr = {"X-Request-ID": rid}
    row_api = {"request_id": rid, "endpoint": "chat_completions",
               "status": "success", "latency_ms": 10,
               "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
    for deduped in (False, True):
        r = iclient.post("/internal/v1/ledger-append", json={
            "target": "api_request_logs", "request_id": rid, "row": row_api},
            headers=_auth(hdr))
        assert r.status_code == 200 and r.json()["deduped"] is deduped, r.text
    conv, msg = _seed_message(db, uid, running=True)
    row_req = {"user_id": uid, "message_id": str(msg.id),
               "request_started_at": "2026-11-27T03:00:00+00:00",
               "latency_ms": 5, "prompt_tokens": 1, "completion_tokens": 1,
               "total_tokens": 2, "status": "success", "is_streaming": False,
               "usage_estimated": False}
    rid2 = rid + "-rl"
    for deduped in (False, True):
        r = iclient.post("/internal/v1/ledger-append", json={
            "target": "request_logs", "request_id": rid2, "row": row_req},
            headers=_auth({"X-Request-ID": rid2}))
        assert r.status_code == 200 and r.json()["deduped"] is deduped, r.text
    rid3 = rid + "-m"
    triplet = {"generation_id": str(msg.id), "conversation_id": str(conv.id),
               "request_id": rid3, "status": "CANCELLED",
               "usage_estimated": True, "priced": False}
    for deduped in (False, True):
        r = iclient.post("/internal/v1/ledger-append", json={
            "target": "messages", "request_id": rid3, "row": triplet},
            headers=_auth({"X-Request-ID": rid3}))
        assert r.status_code == 200 and r.json()["deduped"] is deduped, r.text
    # header/envelope/row all disagree -> 422
    r = iclient.post("/internal/v1/ledger-append", json={
        "target": "api_request_logs", "request_id": "other",
        "row": dict(row_api, request_id="other-row")},
        headers=_auth({"X-Request-ID": rid}))
    assert r.status_code == 422, r.text


def test_guardrail_eval_no_policies_allows(iclient, live_key):
    r = iclient.post("/internal/v1/guardrail-eval",
                      json={"stage": "pre", "text": "hello", "request_id": RID},
                      headers=_auth(HEADERS))
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "allowed"
    r = iclient.post("/internal/v1/guardrail-eval",
                      json={"stage": "pre", "text": "hello"},
                      headers=_auth())
    assert r.status_code == 422, r.text


def test_credential_mint_auth_matrix(iclient, live_provider, monkeypatch):

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "contracts-pytest-token")
    good = {"Authorization": "Bearer contracts-pytest-token",
            "X-Service-Name": "gateway"}
    body = {"provider_id": live_provider["id"], "request_id": RID,
            "purpose": "contracts-pytest"}
    r = iclient.post("/internal/v1/credential-mint", json=body, headers=good)
    assert r.status_code == 200, r.text
    assert r.json()["credential_ref"].startswith("vault:s3-cred:")
    # consume the ref: single-use store burns it exactly once
    from tollms.api.keys.internal import consume_credential_ref

    import asyncio

    first = asyncio.run(consume_credential_ref(r.json()["credential_ref"]))
    assert first is not None and first["request_id"] == RID
    assert asyncio.run(consume_credential_ref(r.json()["credential_ref"])) is None
    r = iclient.post("/internal/v1/credential-mint", json=body)
    assert r.status_code == 401, r.text
    r = iclient.post("/internal/v1/credential-mint", json=body,
                      headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401, r.text
    # N-01 caller gate: valid token but missing/unknown/wrong-service -> 403
    # (gate fires before the store is touched, so the 401/503 precedence
    # above is preserved and the ref is not burned here).
    good_no_svc = {"Authorization": "Bearer contracts-pytest-token"}
    denied = iclient.post("/internal/v1/credential-mint", json=body,
                           headers=good_no_svc)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "FORBIDDEN"
    evil = {"Authorization": "Bearer contracts-pytest-token",
            "X-Service-Name": "evil/9.9"}
    assert iclient.post("/internal/v1/credential-mint", json=body,
                         headers=evil).status_code == 403
    rt = {"Authorization": "Bearer contracts-pytest-token",
          "X-Service-Name": "provider-runtime"}
    assert iclient.post("/internal/v1/credential-mint", json=body,
                         headers=rt).status_code == 403
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    r = iclient.post("/internal/v1/credential-mint", json=body, headers=good)
    assert r.status_code == 503, r.text


def test_runtime_wire_guards_shape(monkeypatch):
    """Runtime seam guards live in tests/runtime_contract (full matrix); here only the
    shape pins the live run proved: canonical gateway-only gate + fail-closed no-token."""
    import asyncio

    from fastapi import Request

    from apps.runtime_app import auth as runtime_auth
    from tollms.core.exceptions import AuthenticationError, ForbiddenError

    assert runtime_auth.GATEWAY_CALLER_PREFIX == "gateway"
    assert not hasattr(runtime_auth, "SERVICE_CALLER_PREFIX")
    with pytest.raises(ForbiddenError):
        runtime_auth.require_service_identity("evil/9.9")
    with pytest.raises(ForbiddenError):
        runtime_auth.require_service_identity("s1-gateway/0.1.0")
    runtime_auth.require_service_identity("gateway/0.1.0")  # no raise
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "contracts-pytest-token")
    with pytest.raises(AuthenticationError):
        asyncio.run(runtime_auth.require_internal_auth(Request({"type": "http", "headers": []})))
