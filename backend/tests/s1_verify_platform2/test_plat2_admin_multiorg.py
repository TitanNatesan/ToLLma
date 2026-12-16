"""Part 8 PLATFORM-GAPS: admin aggregation under multi-org load.

Existing `tests/admin/test_admin_aggregation.py` pins exact sums for a
single-user seed. This file pins the scoping contract when several users
(standing in for several orgs — conversations/messages are user-owned) share
one platform:

* usage/cost/token totals count exactly the live in-window ASSISTANT rows:
  soft-deleted rows, user-role rows and out-of-window rows are excluded;
* per-user rows sum to the platform totals (no double count, no drop);
* total_users counts live accounts only; active_users counts in-window actors;
* dashboard usage agrees with the usage endpoint for the same window;
* the users search matches literally (LIKE wildcards escaped).
"""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.models.conversation import Conversation
from tollms.models.message import Message, MessageStatus, Role
from tollms.models.user import User

WINDOW = {"preset": "last_7d", "timezone": "UTC"}


def _decimal(value) -> Decimal:
    return Decimal(str(value))


def _promote(db: Session, user_id: str) -> None:
    from tollms.models.user import PlatformRole

    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _user(db: Session, email: str, *, deleted: bool = False) -> User:
    user = User(email=email, password_hash="not-used", has_password=True)
    if deleted:
        user.is_deleted = True
        user.deleted_at = datetime.now(timezone.utc)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _assistant(db: Session, *, user_id, conv_id, created_at, prompt=100,
               completion=50, cost="0.30", deleted=False,
               role=Role.ASSISTANT, status=MessageStatus.COMPLETED) -> Message:
    total = prompt + completion
    msg = Message(
        user_id=user_id, conversation_id=conv_id, role=role,
        content="multi-org fixture answer", status=status,
        created_at=created_at, completed_at=created_at,
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=total,
        input_cost=Decimal(cost) / 2, output_cost=Decimal(cost) / 2,
        total_cost=Decimal(cost), latency_ms=100.0,
    )
    if deleted:
        msg.is_deleted = True
        msg.deleted_at = datetime.now(timezone.utc)
    db.add(msg)
    db.flush()
    # Phase 3+: admin aggregations read the canonical ledger. Mirror only
    # in-scope rows (live assistant messages); deleted/user-role rows have
    # no ledger equivalent and stay excluded by construction.
    if role == Role.ASSISTANT and not deleted:
        from tollms.models.accounting import UsageLedger

        db.add(UsageLedger(
            request_id=f"plat2-{msg.id}", source="internal_chat", endpoint="chat",
            status="success" if status == MessageStatus.COMPLETED else status.value.lower(),
            user_id=user_id, conversation_id=conv_id, message_id=msg.id,
            prompt_tokens=prompt, completion_tokens=completion,
            total_tokens=total, input_cost=msg.input_cost,
            output_cost=msg.output_cost, total_cost=msg.total_cost,
            latency_ms=100.0, created_at=created_at,
            request_completed_at=created_at))
        db.flush()
    return msg


def _seed(db: Session):
    now = datetime.now(timezone.utc) - timedelta(hours=1)
    old = datetime.now(timezone.utc) - timedelta(days=60)
    u1 = _user(db, "p2-org1@tollma.ai")
    u2 = _user(db, "p2-org2@tollma.ai")
    _user(db, "p2-gone@tollma.ai", deleted=True)
    c1 = Conversation(user_id=u1.id, title="org1 conv")
    c2 = Conversation(user_id=u2.id, title="org2 conv")
    db.add_all([c1, c2])
    db.commit()
    db.refresh(c1)
    db.refresh(c2)
    # In-scope: 2 rows for u1 (0.30 each), 1 row for u2 (0.60).
    _assistant(db, user_id=u1.id, conv_id=c1.id, created_at=now)
    _assistant(db, user_id=u1.id, conv_id=c1.id, created_at=now)
    _assistant(db, user_id=u2.id, conv_id=c2.id, created_at=now,
               prompt=200, completion=100, cost="0.60")
    # Out-of-scope rows that must never move the totals.
    _assistant(db, user_id=u1.id, conv_id=c1.id, created_at=now, deleted=True)
    _assistant(db, user_id=u1.id, conv_id=c1.id, created_at=now,
               role=Role.USER, status=MessageStatus.COMPLETED)
    _assistant(db, user_id=u2.id, conv_id=c2.id, created_at=old)
    db.commit()
    return u1, u2


def test_multi_user_totals_exact_and_scoped(
    client: TestClient, db: Session, user_factory
) -> None:
    admin = user_factory("p2-adm@tollma.ai")
    _seed(db)
    _promote(db, admin["id"])

    usage = client.get("/api/admin/usage", params=WINDOW).json()
    assert usage["requests"] == 3
    assert usage["failed_requests"] == 0
    assert usage["total_tokens"] == (150 * 2 + 300)
    assert _decimal(usage["total_cost"]) == Decimal("1.20")

    users = client.get("/api/admin/users", params={**WINDOW, "limit": 50}).json()
    rows = {r["email"]: r for r in users["rows"]}
    assert rows["p2-org1@tollma.ai"]["requests"] == 2
    assert rows["p2-org2@tollma.ai"]["requests"] == 1
    assert "p2-gone@tollma.ai" not in rows
    assert sum(r["requests"] for r in rows.values()) == usage["requests"]
    assert sum(r["total_tokens"] for r in rows.values()) == usage["total_tokens"]


def test_user_counts_live_only_and_active_windowed(
    client: TestClient, db: Session, user_factory
) -> None:
    admin = user_factory("p2-adm2@tollma.ai")
    _seed(db)
    _promote(db, admin["id"])

    users = client.get("/api/admin/users", params={**WINDOW, "limit": 50}).json()
    # Live accounts only: the soft-deleted user never counts.
    assert users["total_users"] == 3  # u1, u2, admin
    assert users["active_users"] == 2  # u1 + u2 acted in-window; admin did not
    assert users["new_users"] >= 3


def test_dashboard_usage_agrees_with_usage_endpoint(
    client: TestClient, db: Session, user_factory
) -> None:
    admin = user_factory("p2-adm3@tollma.ai")
    _seed(db)
    _promote(db, admin["id"])

    usage = client.get("/api/admin/usage", params=WINDOW).json()
    dashboard = client.get("/api/admin/dashboard", params=WINDOW).json()
    # KPI Decimals serialize as strings; compare numerically.
    assert _decimal(dashboard["requests"]["value"]) == usage["requests"]
    assert _decimal(dashboard["total_cost"]["value"]) == _decimal(usage["total_cost"])


def test_users_search_matches_literally(
    client: TestClient, db: Session, user_factory
) -> None:
    admin = user_factory("p2-adm4@tollma.ai")
    _seed(db)
    _promote(db, admin["id"])

    r = client.get("/api/admin/users", params={**WINDOW, "search": "%", "limit": 50})
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == []  # no email contains a literal '%'
    r = client.get("/api/admin/users",
                   params={**WINDOW, "search": "p2-org1@tollma.ai", "limit": 50})
    assert [row["email"] for row in r.json()["rows"]] == ["p2-org1@tollma.ai"]
