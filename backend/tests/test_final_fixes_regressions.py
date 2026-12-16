"""Final-fix regressions (post Phase 5):

(a) consecutive unkeyed chats on one conversation get distinct canonical
    request_ids (no conversation-scoped collision); a repeated client_key
    still adopts/idempotizes;
(b) analytics key list is gateway-sources-only (public/public_media/
    public_chat) with NULL provider/model labels safe in dimensions;
(c) NAT64 well-known + IPv4-mapped IPv6 unwrapped for egress/tools/JEV;
(d) provider 402 normalized to non-retryable PROVIDER_ERROR with the
    fixed safe message, provider signals retained, no raw body;
(e) platform /health/live alias.
"""

import asyncio
import ipaddress
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.accounting import UsageLedger

# --- (a) consecutive unkeyed sends -------------------------------------------


def _mock_transport(counter: dict):
    sse = (
        'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": " world"}}]}\n\n'
        'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        assert request.url.path == "/chat/completions"
        return httpx.Response(200, content=sse.encode(),
                              headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handler)


def test_consecutive_unkeyed_sends_distinct_request_ids(
    db: Session, client, user_factory, provider_factory, model_factory,
) -> None:
    from tollms.api.conversations.schemas import ConversationCreate
    from tollms.api.conversations.service import create_conversation
    from tollms.api.gateway import service as gateway_service
    from tollms.api.gateway.schemas import ChatRequest

    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"], context_window=8000)
    conv = create_conversation(
        db,
        ConversationCreate(title="followups",
                           provider_id=uuid.UUID(provider["id"]),
                           model_id=uuid.UUID(model["id"])),
        None,
    )
    counter = {"n": 0}
    for msg in ("first please", "second please"):
        result = asyncio.run(gateway_service.run_chat(
            db,
            ChatRequest(provider_id=uuid.UUID(provider["id"]),
                        model_id=uuid.UUID(model["id"]),
                        conversation_id=conv.id, message=msg),
            _mock_transport(counter), None))
        assert result.content == "Hello world"
    assert counter["n"] == 2  # both sends reached the provider
    db.expire_all()
    rows = list(db.scalars(select(UsageLedger)
                           .where(UsageLedger.conversation_id == conv.id)))
    assert len(rows) == 2
    assert rows[0].request_id != rows[1].request_id
    assert str(conv.id) not in {r.request_id for r in rows}  # never conv-scoped


def test_same_client_key_still_idempotent(
    db: Session, client, user_factory, provider_factory, model_factory,
) -> None:
    from tollms.api.conversations.schemas import ConversationCreate
    from tollms.api.conversations.service import create_conversation
    from tollms.api.gateway import service as gateway_service
    from tollms.api.gateway.schemas import ChatRequest

    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"], context_window=8000)
    conv = create_conversation(
        db,
        ConversationCreate(title="keyed",
                           provider_id=uuid.UUID(provider["id"]),
                           model_id=uuid.UUID(model["id"])),
        None,
    )
    counter = {"n": 0}
    ckey = f"final-ck-{uuid.uuid4().hex[:8]}"

    def _send():
        return asyncio.run(gateway_service.run_chat(
            db,
            ChatRequest(provider_id=uuid.UUID(provider["id"]),
                        model_id=uuid.UUID(model["id"]),
                        conversation_id=conv.id, message="keyed hello",
                        client_key=ckey),
            _mock_transport(counter), None))

    first = _send()
    second = _send()
    assert first.content == second.content == "Hello world"
    assert counter["n"] == 1  # replay adopted, provider not re-called
    db.expire_all()
    rows = list(db.scalars(select(UsageLedger)
                           .where(UsageLedger.request_id == ckey)))
    assert len(rows) == 1


# --- (b) analytics gateway-only list -------------------------------------------


def test_key_list_gateway_sources_only_and_null_labels_safe(
    client: TestClient, db: Session, user_factory,
) -> None:
    user = user_factory(f"final-u-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = uuid.UUID(user["id"])
    created = client.post("/api/v1/keys", json={"name": "FinalFix"})
    assert created.status_code == 201, created.text
    kid = uuid.UUID(created.json()["key"]["id"])

    def _row(source: str, cost: str, **kw):
        return UsageLedger(
            request_id=f"ff-{source}-{uuid.uuid4().hex[:8]}", source=source,
            api_key_id=kid, user_id=uid, status="success",
            total_cost=Decimal(cost), total_tokens=10,
            prompt_tokens=5, completion_tokens=5, endpoint="chat", **kw)

    db.add_all([
        _row("public", "0.01", provider_label="openai", model_label="m1"),
        _row("public_media", "0.02", provider_label="openai", model_label="img"),
        _row("public_chat", "0.03", provider_label="openai", model_label="m2"),
        _row("internal_chat", "0.10", provider_label="openai", model_label="m1"),
        _row("agent_step", "0.20", provider_label="openai", model_label="m1"),
        _row("public", "0.04"),
    ])
    db.commit()

    listed = client.get("/api/analytics/api-keys",
                        params={"preset": "last_7d", "timezone": "UTC"})
    assert listed.status_code == 200, listed.text
    row = {k["key_id"]: k for k in listed.json()["keys"]}[str(kid)]
    assert row["requests"] == 4  # public x2 (incl NULL-label) + media + chat
    assert Decimal(str(row["spend"])) == Decimal("0.10")

    detail = client.get(f"/api/analytics/api-keys/{kid}",
                        params={"preset": "last_7d", "timezone": "UTC"})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["requests"]["total"] == 6  # detail merges every source
    assert body["endpoints"]


# --- (c) NAT64 / mapped ----------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("8.8.8.8", True),
        ("64:ff9b::808:808", True),
        ("64:ff9b::a00:1", False),
        ("64:ff9b::7f00:1", False),
        ("64:ff9b::a9fe:a9fe", False),
        ("::ffff:808:808", True),
        ("::ffff:a00:1", False),
        ("::ffff:7f00:1", False),
        ("169.254.169.254", False),
        ("not-an-ip", False),
    ],
)
def test_is_public_ip_nat64_and_mapped(value, expected) -> None:
    from tollms.core.egress import is_public_ip

    assert is_public_ip(value) is expected
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        parsed = None
    if parsed is not None:
        assert is_public_ip(parsed) is expected


@pytest.mark.parametrize(
    "url,allowed",
    [
        ("https://[64:ff9b::808:808]/v1", True),
        ("https://[64:ff9b::a00:1]/v1", False),
        ("https://[64:ff9b::a9fe:a9fe]/v1", False),
        ("https://[::ffff:808:808]/v1", True),
        ("https://[::ffff:7f00:1]/v1", False),
    ],
)
def test_egress_literal_nat64_and_mapped(url, allowed) -> None:
    from tollms.core.egress import UnsafeEgressError, assert_safe_url

    if allowed:
        assert assert_safe_url(url, resolve_dns=False)
    else:
        with pytest.raises(UnsafeEgressError):
            assert_safe_url(url, resolve_dns=False)


def test_tools_and_jev_share_nat64_validation() -> None:
    from tollms.core.exceptions import ForbiddenError
    from tollms.services.guardrails import jev
    from tollms.services.tools import security as tool_security

    ok = "https://[64:ff9b::808:808]/hook"
    assert tool_security.assert_url_allowed(ok) == ok
    assert jev.base_url_error(ok) is None
    for bad in ("https://[64:ff9b::a00:1]/hook", "https://[::ffff:7f00:1]/hook",
                "https://[64:ff9b::a9fe:a9fe]/hook"):
        with pytest.raises(ForbiddenError):
            tool_security.assert_url_allowed(bad)
        assert jev.base_url_error(bad) is not None


# --- (d) 402 mapping ---------------------------------------------------------------


def test_provider_402_normalized_non_retryable_sanitized() -> None:
    from apps.runtime_app.wiring import provider_error_payload
    from tollms.core.exceptions import (
        ProviderError,
        ProviderHTTPError,
        classify_provider_failure,
    )

    exc = ProviderHTTPError(402, provider_code="billing_exhausted",
                            message="provider error 402: card declined sk-secret-123 raw body")
    classified = classify_provider_failure(exc)
    assert isinstance(classified, ProviderError)
    assert classified.code.value == "PROVIDER_ERROR"
    assert classified.retryable is False
    assert classified.message == "provider payment required"
    assert "sk-secret" not in classified.message and "card declined" not in classified.message
    assert classified.provider_status == 402
    assert classified.provider_code == "billing_exhausted"

    status, payload = provider_error_payload(exc, "req-402")
    assert payload["provider_status"] == 402
    assert payload["provider_code"] == "billing_exhausted"
    assert payload["error"]["code"] == "PROVIDER_ERROR"
    assert payload["error"]["retryable"] is False
    assert payload["error"]["message"] == "provider payment required"
    assert payload["request_id"] == "req-402"
    assert status == 502

    raw = RuntimeError("402 Payment Required: invoice raw body sk-other")
    raw.provider_status = 402  # type: ignore[attr-defined]
    out = classify_provider_failure(raw)
    assert out.code.value == "PROVIDER_ERROR" and out.retryable is False
    assert out.message == "provider payment required"
    assert out.provider_status == 402
    assert "sk-other" not in out.message


# --- (e) health ----------------------------------------------------------------------


def test_platform_health_live_alias(client: TestClient) -> None:
    r = client.get("/health/live")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok"}
    assert client.get("/health").status_code == 200
