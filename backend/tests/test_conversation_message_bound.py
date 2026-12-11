"""BE-14 bounded conversation-message window: oldest-10k pin, newest dropped.

``conv_service.list_messages`` caps per-conversation loads at 10_000 rows in
``(created_at, id)`` document order (no truncation signal — newest rows past
the bound are simply absent). Factory-seeded (bulk insert, explicit
per-second timestamps for a deterministic order); no network, no app boot.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from tollms.api.conversations import service as conv_service
from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import create_conversation, list_messages
from tollms.models.message import Message, Role

TOTAL = 10_005
BOUND = 10_000


def _seed_huge(db: Session, user_id: uuid.UUID):
    conv = create_conversation(db, ConversationCreate(title="huge"), user_id)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.add_all(
        [
            Message(
                user_id=user_id,
                conversation_id=conv.id,
                role=Role.USER,
                content=f"m-{i}",
                created_at=base + timedelta(seconds=i),
            )
            for i in range(TOTAL)
        ]
    )
    db.commit()
    return conv


def test_list_messages_keeps_oldest_10k_in_document_order(
    db: Session, client, user_factory
) -> None:
    user_factory()
    user_id = uuid.UUID(client.get("/auth/me").json()["id"])
    conv = _seed_huge(db, user_id)

    rows = list_messages(db, conv.id, user_id)

    assert len(rows) == BOUND
    assert [m.content for m in rows] == [f"m-{i}" for i in range(BOUND)]
    assert rows[0].created_at < rows[-1].created_at
    contents = {m.content for m in rows}
    assert "m-10000" not in contents and "m-10004" not in contents
