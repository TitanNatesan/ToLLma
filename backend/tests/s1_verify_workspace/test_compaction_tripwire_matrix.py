"""Workspace cell: compaction tripwire matrix (exact boundaries + degenerate inputs).

Pins the threshold edge semantics that serial threshold tests leave open:

* manual at EXACTLY 20% compacts (``usage_before < min_ratio`` rejects —
  the boundary itself is allowed);
* manual matrix {399 -> 422, 400 -> 200} on a 2000-token window;
* whitespace-only history above the tripwire yields an empty transcript ->
  422 "nothing to summarize" (estimate counts bytes, transcript skips
  blanks), history preserved, no summary row;
* an empty-string summary -> 422, history preserved, no summary row
  (summarizer-*exception* is covered elsewhere; empty *content* is not).

Deterministic injected summarizer fakes; no provider HTTP.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from tollms.api.conversations import compaction
from tollms.api.conversations import service as conv_service
from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    active_path,
    add_message,
    create_conversation,
)
from tollms.core.exceptions import ValidationError
from tollms.models.message import MessageStatus, Role

WINDOW = 2000  # manual edge 400 tokens, auto edge 1600


def _fake_summarizer(text="Canned summary."):
    async def _fn(adapter, instruction, transcript):
        return text

    return _fn


def _owned(db, client, user_factory, provider_factory, model_factory,
           email="trip@tollma.ai", **mkw):
    mkw.setdefault("context_window", WINDOW)
    user_factory(email=email)
    provider = provider_factory()
    model = model_factory(provider["id"], **mkw)
    return uuid.UUID(client.get("/auth/me").json()["id"]), provider, model


def _conv(db, user_id, provider, model, title="Tripwire"):
    return create_conversation(
        db,
        ConversationCreate(
            title=title,
            provider_id=uuid.UUID(provider["id"]),
            model_id=uuid.UUID(model["id"]),
        ),
        user_id,
    )


def _provider_model(db, provider, model):
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel

    return db.get(Provider, uuid.UUID(provider["id"])), db.get(
        AIModel, uuid.UUID(model["id"]))


def _adapter_ns():
    ns = SimpleNamespace(chat_calls=[])

    async def _chat(messages, tools=None, tool_choice=None):
        ns.chat_calls.append(messages)
        raise AssertionError("provider adapter must not be called")

    ns.chat = _chat
    return ns


def _summaries(db, conv, user_id):
    return [r for r in conv_service.list_messages(db, conv.id, user_id)
            if r.role == Role.SUMMARY]


def test_manual_exact_threshold_compacts(db, client, user_factory,
                                         provider_factory, model_factory):
    """usage_before == 20.0% exactly is allowed (only strictly-below 422s)."""
    user_id, provider, model = _owned(db, client, user_factory,
                                      provider_factory, model_factory)
    conv = _conv(db, user_id, provider, model)
    # 1568 chars -> 392 tokens + 8 framing = 400 == 20% of 2000.
    add_message(db, conv.id, Role.USER, "x" * 1568, user_id=user_id)
    compaction.set_summarizer(_fake_summarizer("manual edge summary"))

    r = client.post(f"/api/v1/conversations/{conv.id}/compact")
    assert r.status_code == 200, r.text
    assert r.json()["usage_before"] == 400 / WINDOW
    assert len(_summaries(db, conv, user_id)) == 1


def test_manual_just_below_threshold_422(db, client, user_factory,
                                         provider_factory, model_factory):
    """399 tokens on a 2000 window -> 422, no summary row, history intact."""
    user_id, provider, model = _owned(db, client, user_factory,
                                      provider_factory, model_factory,
                                      email="matrix@tollma.ai")
    conv = _conv(db, user_id, provider, model)
    # 1567 chars -> 391 + 8 = 399 < 400.
    msg = add_message(db, conv.id, Role.USER, "x" * 1567, user_id=user_id)
    compaction.set_summarizer(_fake_summarizer("never"))

    r = client.post(f"/api/v1/conversations/{conv.id}/compact")
    assert r.status_code == 422, r.text
    assert "minimum 20%" in r.json()["error"]["message"]
    db.expire_all()
    assert _summaries(db, conv, user_id) == []
    assert [m.id for m in active_path(db, conv.id, user_id)] == [msg.id]


def test_blank_history_above_tripwire_has_no_transcript(
        db, client, user_factory, provider_factory, model_factory):
    """Whitespace counts for the estimate but yields an empty transcript:
    422, nothing persisted, nothing sent."""
    user_id, provider, model = _owned(db, client, user_factory,
                                      provider_factory, model_factory,
                                      email="blank@tollma.ai")
    conv = _conv(db, user_id, provider, model)
    # 1600 spaces -> 408 estimate (>= 400) but blank transcript.
    blank = add_message(db, conv.id, Role.USER, " " * 1600, user_id=user_id)
    compaction.set_summarizer(_fake_summarizer("never"))
    record = _adapter_ns()

    async def _main():
        p, m = _provider_model(db, provider, model)
        await compaction.compact_conversation(
            db, conv_id=conv.id, user_id=user_id, trigger="manual",
            provider=p, model=m, adapter=record, window=WINDOW)

    with pytest.raises(ValidationError, match="nothing to summarize"):
        asyncio.run(_main())
    assert record.chat_calls == []
    db.expire_all()
    assert _summaries(db, conv, user_id) == []
    assert conv_service.list_messages(db, conv.id, user_id)[0].id == blank.id


def test_empty_summary_preserves_history(db, client, user_factory,
                                         provider_factory, model_factory):
    """A summarizer returning blank content 422s without touching history."""
    user_id, provider, model = _owned(db, client, user_factory,
                                      provider_factory, model_factory,
                                      email="empty@tollma.ai")
    conv = _conv(db, user_id, provider, model)
    add_message(db, conv.id, Role.USER, "q " * 800, user_id=user_id)
    add_message(db, conv.id, Role.ASSISTANT, "a " * 800, user_id=user_id)
    before = [m.id for m in active_path(db, conv.id, user_id)]
    compaction.set_summarizer(_fake_summarizer("   \n  "))
    record = _adapter_ns()

    async def _main():
        p, m = _provider_model(db, provider, model)
        await compaction.compact_conversation(
            db, conv_id=conv.id, user_id=user_id, trigger="manual",
            provider=p, model=m, adapter=record, window=WINDOW)

    with pytest.raises(ValidationError, match="no content"):
        asyncio.run(_main())
    assert record.chat_calls == []
    db.expire_all()
    assert _summaries(db, conv, user_id) == []
    assert [m.id for m in active_path(db, conv.id, user_id)] == before
    assert all(m.status == MessageStatus.COMPLETED
               for m in conv_service.list_messages(db, conv.id, user_id))
