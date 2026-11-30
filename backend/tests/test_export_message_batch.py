"""DB-08: batched export message fetch (single IN query, grouped per conversation)."""

import uuid

from sqlalchemy import event
from sqlalchemy.orm import Session

from tollms.api.conversations.service import list_messages, list_messages_batched
from tollms.models.conversation import Conversation
from tollms.models.message import Message, Role
from tollms.models.user import User


def _make_user(db: Session) -> User:
    user = User(email=f"batch-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _seed_conversation(db: Session, user: User, title: str, n: int) -> Conversation:
    conv = Conversation(user_id=user.id, title=title)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    for i in range(n):
        db.add(
            Message(
                user_id=user.id,
                conversation_id=conv.id,
                role=Role.USER if i % 2 == 0 else Role.ASSISTANT,
                content=f"{title}-m{i}",
                version_number=i + 1,
            )
        )
    db.commit()
    return conv


def _message_query_count(db: Session, fn):
    """Run fn() counting only statements that touch the messages table."""
    engine = db.get_bind()
    seen: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        if "messages" in statement.lower():
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return result, seen


def test_batched_matches_list_messages_shape_and_order(db: Session):
    user = _make_user(db)
    convs = [_seed_conversation(db, user, f"c{i}", 3) for i in range(3)]
    ids = [c.id for c in convs]

    grouped, seen = _message_query_count(db, lambda: list_messages_batched(db, ids))

    assert set(grouped.keys()) == set(ids)  # every requested id gets a key
    for conv in convs:
        expected = list_messages(db, conv.id, user.id)
        got = grouped[conv.id]
        assert [m.id for m in got] == [m.id for m in expected]  # same order/filter
        assert [m.content for m in got] == [m.content for m in expected]  # same shape
    assert len(seen) == 1 and " in " in seen[0].lower()  # 1 IN query for messages


def test_batched_query_count_constant_in_n(db: Session):
    user = _make_user(db)
    ids3 = [_seed_conversation(db, user, f"n3-{i}", 2).id for i in range(3)]
    _, seen3 = _message_query_count(db, lambda: list_messages_batched(db, ids3))

    ids6 = ids3 + [_seed_conversation(db, user, f"n6-{i}", 2).id for i in range(3)]
    grouped6, seen6 = _message_query_count(db, lambda: list_messages_batched(db, ids6))

    assert len(seen3) <= 1  # ceiling: single message-fetch query
    assert len(seen6) <= 1
    assert len(seen6) == len(seen3)  # independent of N (3 -> 6, no growth)
    assert set(grouped6.keys()) == set(ids6)
    assert all(len(grouped6[cid]) == 2 for cid in ids6)


def test_batched_missing_id_returns_empty(db: Session):
    user = _make_user(db)
    conv = _seed_conversation(db, user, "present", 2)
    ghost = uuid.uuid4()

    grouped, _ = _message_query_count(db, lambda: list_messages_batched(db, [conv.id, ghost]))

    assert grouped[conv.id] != []
    assert grouped[ghost] == []  # missing -> []
    assert grouped.get(ghost, None) is not None  # key exists via .get


def test_batched_excludes_deleted_and_empty_input(db: Session):
    user = _make_user(db)
    conv = _seed_conversation(db, user, "del", 3)
    doomed = list_messages(db, conv.id, user.id)[1]
    doomed.is_deleted = True
    db.commit()

    grouped, _ = _message_query_count(db, lambda: list_messages_batched(db, [conv.id]))
    expected = list_messages(db, conv.id, user.id)

    assert doomed.id not in [m.id for m in grouped[conv.id]]  # deleted excluded
    assert [m.id for m in grouped[conv.id]] == [m.id for m in expected]  # parity

    empty, seen = _message_query_count(db, lambda: list_messages_batched(db, []))
    assert empty == {}
    assert seen == []  # no query for empty input
