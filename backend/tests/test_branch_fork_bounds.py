"""REL-02 fork bounds: message/attachment caps, single-commit window, throttle.

Cap tests monkeypatch MAX_BRANCH_* down (same code path, no 500-row setup).
Throttle tests swap check_fixed_window around the fork POST only (setup runs
on the real limiter; no 60s sleeps, no Valkey dependency). The crash-window
test pins structure via source order: a behavioral mid-transaction crash is
infeasible without fault hooks.
"""

import inspect
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import add_message, create_conversation
from tollms.api.messages import service as message_service
from tollms.core import rate_limit as rate_limiter
from tollms.core.exceptions import ServiceUnavailableError, TooManyRequestsError
from tollms.models.attachment import Attachment
from tollms.models.conversation import Conversation
from tollms.models.message import Role


def _setup(client, user_factory, provider_factory, model_factory):
    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"])
    return provider, model


def _uid(client) -> uuid.UUID:
    return uuid.UUID(client.get("/auth/me").json()["id"])


def _conv(db: Session, user_id: uuid.UUID, provider, model, title: str = "T"):
    return create_conversation(
        db,
        ConversationCreate(
            title=title,
            provider_id=uuid.UUID(provider["id"]),
            model_id=uuid.UUID(model["id"]),
        ),
        user_id,
    )


def _msg(db: Session, conv, text: str, user_id: uuid.UUID, provider=None, model=None):
    kw: dict = {"user_id": user_id}
    if provider is not None:
        kw["provider_id"] = uuid.UUID(provider["id"])
        kw["model_id"] = uuid.UUID(model["id"])
    return add_message(db, conv.id, Role.USER, text, **kw)


def _allow_forks(monkeypatch) -> None:
    async def _ok(**kwargs):
        return None

    monkeypatch.setattr("tollms.core.rate_limit.check_fixed_window", _ok)


def _rollback_request_boundary(db: Session) -> None:
    """Emulate production's per-request session teardown (core/dependencies.py:29-35:
    get_db closes without commit, so the flushed-but-uncommitted branch row rolls
    back). The test client fixture shares one session across requests, which would
    otherwise keep showing the never-committed row."""
    db.rollback()


# --- happy path still copies with lineage intact ---


def test_happy_path_fork_copies_with_lineage(
    db: Session, client, user_factory, provider_factory, model_factory, monkeypatch
):
    _allow_forks(monkeypatch)
    provider, model = _setup(client, user_factory, provider_factory, model_factory)
    user_id = _uid(client)
    conv = _conv(db, user_id, provider, model, "Source")
    m1 = _msg(db, conv, "first", user_id)
    m2 = _msg(db, conv, "second", user_id, provider, model)
    db.add(Attachment(user_id=user_id, conversation_id=conv.id, message_id=m1.id,
                      filename="n.txt", mime_type="text/plain", kind="document",
                      file_size=2, storage_path="shared/bytes.bin", extracted_text="hi"))
    db.commit()

    r = client.post(f"/api/v1/conversations/{conv.id}/branches",
                    json={"message_id": str(m2.id), "branch_name": "Fork"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["message_count"] == 2

    branch = db.get(Conversation, uuid.UUID(body["conversation_id"]))
    assert branch is not None
    assert branch.parent_conversation_id == conv.id  # lineage intact
    assert branch.branch_from_message_id == m2.id
    copies = db.execute(
        select(Attachment).where(Attachment.conversation_id == branch.id)
    ).scalars().all()
    assert len(copies) == 1 and copies[0].message_id != m1.id

    tree = client.get(f"/api/v1/conversations/{conv.id}/branches")
    assert tree.status_code == 200, tree.text
    assert len(tree.json()["children"]) == 1


# --- over-cap forks: 422 with fork-later guidance, no orphan branch row ---


def test_over_cap_message_fork_422_no_orphan(
    db: Session, client, user_factory, provider_factory, model_factory, monkeypatch
):
    _allow_forks(monkeypatch)
    monkeypatch.setattr(message_service, "MAX_BRANCH_MESSAGES", 2)
    provider, model = _setup(client, user_factory, provider_factory, model_factory)
    user_id = _uid(client)
    conv = _conv(db, user_id, provider, model, "Big")
    msgs = [_msg(db, conv, f"m{i}", user_id) for i in range(3)]
    db.commit()

    r = client.post(f"/api/v1/conversations/{conv.id}/branches",
                    json={"message_id": str(msgs[-1].id)})
    assert r.status_code == 422, r.text
    assert "fork from a later message" in r.text
    _rollback_request_boundary(db)

    tree = client.get(f"/api/v1/conversations/{conv.id}/branches")
    assert tree.status_code == 200, tree.text
    assert tree.json()["children"] == []  # rolled back: no orphan branch row


def test_over_cap_attachment_fork_422_no_orphan(
    db: Session, client, user_factory, provider_factory, model_factory, monkeypatch
):
    _allow_forks(monkeypatch)
    monkeypatch.setattr(message_service, "MAX_BRANCH_ATTACHMENTS", 1)
    provider, model = _setup(client, user_factory, provider_factory, model_factory)
    user_id = _uid(client)
    conv = _conv(db, user_id, provider, model, "ManyFiles")
    m1 = _msg(db, conv, "first", user_id)
    for i in range(2):
        db.add(Attachment(user_id=user_id, conversation_id=conv.id, message_id=m1.id,
                          filename=f"f{i}.txt", mime_type="text/plain", kind="document",
                          file_size=1, storage_path=f"shared/{i}.bin",
                          extracted_text="x"))
    db.commit()

    r = client.post(f"/api/v1/conversations/{conv.id}/branches",
                    json={"message_id": str(m1.id)})
    assert r.status_code == 422, r.text
    assert "fork from a later message" in r.text
    _rollback_request_boundary(db)

    tree = client.get(f"/api/v1/conversations/{conv.id}/branches")
    assert tree.status_code == 200, tree.text
    assert tree.json()["children"] == []  # rolled back: no orphan branch row


# --- fork throttle: 429 past cap, 503 fail-closed when Valkey is down ---


def test_fork_throttle_past_cap_429(
    db: Session, client, user_factory, provider_factory, model_factory
):
    provider, model = _setup(client, user_factory, provider_factory, model_factory)
    user_id = _uid(client)
    conv = _conv(db, user_id, provider, model, "T")
    m1 = _msg(db, conv, "hi", user_id)
    db.commit()

    async def _deny(**kwargs):
        raise TooManyRequestsError("too many requests, please try again later", retry_after=5)

    orig = rate_limiter.check_fixed_window
    rate_limiter.check_fixed_window = _deny
    try:
        r = client.post(f"/api/v1/conversations/{conv.id}/branches",
                        json={"message_id": str(m1.id)})
    finally:
        rate_limiter.check_fixed_window = orig
    assert r.status_code == 429, r.text


def test_fork_throttle_valkey_down_503(
    db: Session, client, user_factory, provider_factory, model_factory
):
    provider, model = _setup(client, user_factory, provider_factory, model_factory)
    user_id = _uid(client)
    conv = _conv(db, user_id, provider, model, "T")
    m1 = _msg(db, conv, "hi", user_id)
    db.commit()

    async def _down(**kwargs):
        raise ServiceUnavailableError("authentication temporarily unavailable")

    orig = rate_limiter.check_fixed_window
    rate_limiter.check_fixed_window = _down
    try:
        r = client.post(f"/api/v1/conversations/{conv.id}/branches",
                        json={"message_id": str(m1.id)})
    finally:
        rate_limiter.check_fixed_window = orig
    assert r.status_code == 503, r.text


# --- single-commit window: shape assert (behavioral crash test infeasible) ---


def test_single_commit_after_index_shape() -> None:
    """Flush + index happen before the ONE commit: a crash leaves nothing
    behind (rollback) instead of a committed-but-unindexed branch. A live
    mid-transaction crash cannot be injected without fault hooks in the
    service, so this pins the ordering structurally. (REL-02)"""
    src = inspect.getsource(message_service.create_branch)
    flush_at = src.index("db.flush()")
    index_at = src.index("search_engine.index_conversation(db, branch)")
    commit_at = src.index("db.commit()")
    assert flush_at < index_at < commit_at
    assert src.count("db.commit()") == 1
