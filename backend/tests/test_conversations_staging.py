"""Residual commit-free staging: commit=False stages, the caller commits once.

Source shapes (read-only; never edited by this suite):
- backend/src/tollms/api/conversations/service.py:306-406 (add_message commit flag;
  staged branch :387-394 flushes + Valkey drop + _index_message(commit=False), no commit;
  flush-conflict path :375-383 rolls back the whole txn -> all-or-nothing)
- backend/src/tollms/api/conversations/service.py:409-444 (_index_message commit flag;
  commit=False flushes the index row into the caller's txn, no commit, no rollback)
- backend/src/tollms/api/conversations/service.py:931-938 (touch commit flag)
- backend/src/tollms/api/gateway/service.py:1320-1332 (run_chat stages user+assistant
  with commit=False), :1367-1400 (inline touch stamp + request-log staging, ONE
  commit at :1400)

Isolated TEST DB only via the conftest `db` fixture (Base.metadata.create_all;
hard-cleaned between tests). Graphify stale; grep only. Staged Valkey drops are
cache-only (safe pre-commit); suite Valkey is DB 15 via conftest.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    add_message,
    create_conversation,
    touch,
)
from tollms.models.conversation import Conversation
from tollms.models.message import Message, Role
from tollms.models.message_history import GenerationRun


def _user_id(client, user_factory) -> uuid.UUID:
    user_factory()
    return uuid.UUID(client.get("/auth/me").json()["id"])


def _fresh(db: Session) -> Session:
    """A second session on the same engine: sees only committed rows."""
    return sessionmaker(bind=db.get_bind())()


def _message_count(db: Session, conv_id: uuid.UUID) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.conversation_id == conv_id, Message.is_deleted.is_(False))
    ) or 0


def test_staged_message_invisible_until_caller_commits(
    db: Session, client, user_factory
) -> None:
    uid = _user_id(client, user_factory)
    conv = create_conversation(db, ConversationCreate(title="T"), uid)

    staged = add_message(db, conv.id, Role.USER, "staged hello", user_id=uid, commit=False)
    assert staged.id is not None  # flush assigned the id; no commit yet

    fresh = _fresh(db)
    try:
        assert fresh.get(Message, staged.id) is None
    finally:
        fresh.close()

    db.commit()  # the caller-owned commit

    fresh = _fresh(db)
    try:
        assert fresh.get(Message, staged.id) is not None
    finally:
        fresh.close()


def test_rollback_discards_staged_rows_all_or_nothing(
    db: Session, client, user_factory
) -> None:
    uid = _user_id(client, user_factory)
    conv = create_conversation(db, ConversationCreate(title="T"), uid)
    conv_id = conv.id
    fresh = _fresh(db)
    try:
        before = fresh.get(Conversation, conv_id).updated_at
    finally:
        fresh.close()

    # Crash-before-commit with only the USER row staged: no orphan USER survives.
    u = add_message(db, conv_id, Role.USER, "orphan?", user_id=uid, commit=False)
    db.rollback()
    fresh = _fresh(db)
    try:
        assert _message_count(fresh, conv_id) == 0
        assert fresh.get(Message, u.id) is None
    finally:
        fresh.close()

    # Full block staged (user + assistant + touch stamp), then lost: nothing survives.
    u2 = add_message(db, conv_id, Role.USER, "q", user_id=uid, commit=False)
    a2 = add_message(db, conv_id, Role.ASSISTANT, "a", user_id=uid, commit=False)
    touch(db, db.get(Conversation, conv_id), commit=False)
    db.rollback()
    fresh = _fresh(db)
    try:
        assert _message_count(fresh, conv_id) == 0
        assert fresh.get(Message, u2.id) is None
        assert fresh.get(Message, a2.id) is None
        assert fresh.get(Conversation, conv_id).updated_at == before
    finally:
        fresh.close()
    # NOTE: the flush-conflict path (service.py:375-383) shares this exact
    # db.rollback() whole-txn discard; forcing a real sibling-version race here
    # is infeasible without corrupting the version UQ, so the explicit-rollback
    # discard above stands in for the all-or-nothing property.


def test_default_commit_true_callers_still_durable(
    db: Session, client, user_factory
) -> None:
    """Representative default caller (incl. the edit-sibling path): durable at once."""
    uid = _user_id(client, user_factory)
    conv = create_conversation(db, ConversationCreate(title="T"), uid)

    u = add_message(db, conv.id, Role.USER, "q", user_id=uid)  # commit=True default
    a1 = add_message(db, conv.id, Role.ASSISTANT, "a1", user_id=uid)
    a2 = add_message(
        db, conv.id, Role.ASSISTANT, "a2", user_id=uid,
        parent_message_id=u.id, use_active_leaf=False,  # edit-sibling path
    )  # commit=True default

    fresh = _fresh(db)  # no further commit: defaults already persisted
    try:
        assert fresh.get(Message, u.id) is not None
        assert fresh.get(Message, a1.id) is not None
        assert fresh.get(Message, a2.id) is not None
        assert a2.version_number == 2
    finally:
        fresh.close()


def test_single_commit_block_shares_one_commit_no_orphan(
    db: Session, client, user_factory
) -> None:
    """Event-counting variant (not a second live run_chat test).

    DB-05 test_run_chat_happy_path (test_db05_txn_gaps.py:149) already proves the
    live gateway path persists user + assistant + run + request-log. This test
    proves the stronger property on the same block shape
    (gateway/service.py:1320-1400): user + assistant + touch stamp + run row
    stage with ZERO commits and go durable with exactly ONE caller commit --
    so a crash before that commit can never leave an orphan USER row (see the
    rollback test above for the crash half).
    """
    uid = _user_id(client, user_factory)
    conv = create_conversation(db, ConversationCreate(title="T"), uid)
    conv_id = conv.id

    commits: list[int] = []
    orig_commit = db.commit

    def counting() -> None:
        commits.append(1)
        return orig_commit()

    db.commit = counting  # type: ignore[method-assign]
    try:
        user_msg = add_message(
            db, conv_id, Role.USER, "hi", user_id=uid, commit=False,
        )
        assert commits == []
        assistant = add_message(
            db, conv_id, Role.ASSISTANT, "Hello world", user_id=uid,
            usage=(10, 5, 15), commit=False,
        )
        assert commits == []
        touch(db, db.get(Conversation, conv_id), commit=False)
        db.add(
            GenerationRun(
                message_id=assistant.id, user_id=uid, generation_number=1,
                content="Hello world", status="completed", is_active=True,
            )
        )
        assert commits == []  # non-blank content also staged _index_message commit-free
        db.commit()  # the single caller-owned commit (gateway :1400)
    finally:
        db.commit = orig_commit  # type: ignore[method-assign]
    assert len(commits) == 1

    fresh = _fresh(db)
    try:
        assert fresh.get(Message, user_msg.id) is not None
        asst = fresh.get(Message, assistant.id)
        assert asst is not None and asst.role == Role.ASSISTANT
        runs = fresh.scalars(
            select(GenerationRun).where(GenerationRun.message_id == assistant.id)
        ).all()
        assert len(runs) == 1 and runs[0].is_active is True
        assert _message_count(fresh, conv_id) == 2  # no orphan USER without its pair
    finally:
        fresh.close()
