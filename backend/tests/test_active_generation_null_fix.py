"""DEF-QA-08 pins: active-generation returns 200 null when nothing is running."""

import uuid
from datetime import datetime, timezone

from tollms.api.conversations.service import add_message
from tollms.models.message import MessageStatus, Role


def _conv(client, title: str = "c") -> dict:
    r = client.post("/api/v1/conversations", json={"title": title})
    assert r.status_code == 201, r.text
    return r.json()


def test_finished_conversation_returns_200_null(client, db, user_factory) -> None:
    user = user_factory("active-none@tollma.ai")
    conv = _conv(client)
    add_message(
        db,
        uuid.UUID(conv["id"]),
        Role.ASSISTANT,
        "final answer",
        status=MessageStatus.COMPLETED,
        user_id=uuid.UUID(user["id"]),
    )
    r = client.get(f"/api/v1/conversations/{conv['id']}/active-generation")
    assert r.status_code == 200, r.text
    assert r.json() is None


def test_unknown_conversation_still_404(client, user_factory) -> None:
    user_factory("active-unknown@tollma.ai")
    r = client.get(f"/api/v1/conversations/{uuid.uuid4()}/active-generation")
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_foreign_conversation_still_404(client, user_factory) -> None:
    user_factory("active-owner@tollma.ai")
    conv = _conv(client)
    user_factory("active-stranger@tollma.ai")
    r = client.get(f"/api/v1/conversations/{conv['id']}/active-generation")
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_running_generation_returns_payload(client, db, user_factory) -> None:
    user = user_factory("active-running@tollma.ai")
    conv = _conv(client)
    started = datetime.now(timezone.utc)
    msg = add_message(
        db,
        uuid.UUID(conv["id"]),
        Role.ASSISTANT,
        "partial",
        status=MessageStatus.RUNNING,
        started_at=started,
        user_id=uuid.UUID(user["id"]),
    )
    r = client.get(f"/api/v1/conversations/{conv['id']}/active-generation")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["generation_id"] == str(msg.id)
    assert body["message_id"] == str(msg.id)
    assert body["conversation_id"] == conv["id"]
    assert body["status"] == "running"
    assert body["current_content"] == "partial"
    assert body["started_at"] is not None
