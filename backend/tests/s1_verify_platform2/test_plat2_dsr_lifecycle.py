"""Part 8 PLATFORM-GAPS: DSR lifecycle follow-ups.

Existing `tests/test_privacy_dsr.py` pins submit/list/illegal-transition,
terminal immutability, rejection-reason, cross-user 404, export shape and
erasure scheduling. This file closes the remaining lifecycle gaps:

* every DSR type runs the full approve path (correction/grievance, not just
  erasure/access/portability);
* partially_fulfilled is terminal with or without a reason_code;
* rejected persists reason_code + decided_by == actor;
* consents are cross-user isolated; functional stays non-withdrawable;
* export contains only the caller's data when two users both have data.
"""

import uuid

import tollms.models.privacy  # noqa: F401 — register tables before create_all
from tollms.models.conversation import Conversation
from tollms.models.message import Message, MessageStatus, Role
from tollms.models.privacy import DSRRequest
from tests.test_privacy_helpers import privacy_client


def _uid(user: dict) -> uuid.UUID:
    return uuid.UUID(user["id"])


def _submit(pc, dtype="access", detail=None):
    payload = {"type": dtype}
    if detail:
        payload["detail"] = detail
    return pc.post("/api/v1/privacy/dsr", json=payload)


def _drive(pc, dsr_id, *states):
    for nxt in states:
        r = pc.patch(f"/api/v1/privacy/dsr/{dsr_id}", json={"to_status": nxt})
        assert r.status_code == 200, r.text
    return pc.get(f"/api/v1/privacy/dsr/{dsr_id}").json()


def test_correction_full_lifecycle_decided_by_actor(client, db, user_factory):
    user = user_factory("p2-corr@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    dsr_id = _submit(pc, "correction", "fix my display name").json()["id"]
    body = _drive(pc, dsr_id, "under_review", "in_progress", "fulfilled")
    assert body["status"] == "fulfilled"
    assert body["fulfilled_at"] is not None
    row = db.get(DSRRequest, uuid.UUID(dsr_id))
    assert row is not None and row.decided_by == uid
    assert [e["to_status"] for e in body["events"]] == [
        "submitted", "under_review", "in_progress", "fulfilled",
    ]
    db_events = row.events
    assert [e.to_status for e in db_events] == [
        "submitted", "under_review", "in_progress", "fulfilled",
    ]
    assert all(e.actor == uid for e in db_events if e.from_status is not None)


def test_grievance_full_lifecycle(client, db, user_factory):
    user = user_factory("p2-griev@tollma.ai")
    pc = privacy_client(db, _uid(user))
    dsr_id = _submit(pc, "grievance", "billing dispute").json()["id"]
    body = _drive(pc, dsr_id, "under_review", "in_progress", "fulfilled")
    assert body["status"] == "fulfilled"
    assert body["detail"] == "billing dispute"


def test_partially_fulfilled_terminal_without_reason(client, db, user_factory):
    user = user_factory("p2-partial@tollma.ai")
    pc = privacy_client(db, _uid(user))
    dsr_id = _submit(pc, "access").json()["id"]
    body = _drive(pc, dsr_id, "under_review", "in_progress", "partially_fulfilled")
    assert body["status"] == "partially_fulfilled"
    assert body["reason_code"] is None
    assert body["fulfilled_at"] is not None
    locked = pc.patch(f"/api/v1/privacy/dsr/{dsr_id}", json={"to_status": "fulfilled"})
    assert locked.status_code == 422, locked.text
    assert "closed" in locked.json()["error"]["message"]


def test_rejected_persists_reason_and_decided_by(client, db, user_factory):
    user = user_factory("p2-rej@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    dsr_id = _submit(pc, "erasure").json()["id"]
    pc.patch(f"/api/v1/privacy/dsr/{dsr_id}", json={"to_status": "under_review"})
    r = pc.patch(
        f"/api/v1/privacy/dsr/{dsr_id}",
        json={"to_status": "rejected", "reason_code": "unverified_identity"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["reason_code"] == "unverified_identity"
    row = db.get(DSRRequest, uuid.UUID(dsr_id))
    assert row is not None and row.decided_by == uid and row.fulfilled_at is not None
    locked = pc.patch(
        f"/api/v1/privacy/dsr/{dsr_id}",
        json={"to_status": "under_review", "note": "reopen"},
    )
    assert locked.status_code == 422, locked.text


def test_consents_cross_user_isolated_and_functional_guarded(client, db, user_factory):
    a = user_factory("p2-ca@tollma.ai")
    b = user_factory("p2-cb@tollma.ai")
    pa, pb = privacy_client(db, _uid(a)), privacy_client(db, _uid(b))
    assert pa.put("/api/v1/privacy/consents", json={"category": "analytics", "granted": True}).status_code == 200
    assert pa.put("/api/v1/privacy/consents", json={"category": "marketing", "granted": False}).status_code == 200
    assert [c["category"] for c in pb.get("/api/v1/privacy/consents").json()] == []
    assert {c["category"] for c in pa.get("/api/v1/privacy/consents").json()} == {"analytics", "marketing"}
    # functional is required: withdrawing is a 422, never a silent success.
    denied = pa.put("/api/v1/privacy/consents", json={"category": "functional", "granted": False})
    assert denied.status_code == 422, denied.text


def test_export_two_users_no_cross_leak(client, db, user_factory):
    a = user_factory("p2-ea@tollma.ai")
    b = user_factory("p2-eb@tollma.ai")
    for user, title, content in (
        (a, "Alpha conv", "alpha-only content"),
        (b, "Beta conv", "beta-only content"),
    ):
        uid = _uid(user)
        db.add(Conversation(id=uuid.uuid4(), user_id=uid, title=title))
        db.commit()
        conv = db.query(Conversation).filter_by(user_id=uid, title=title).one()
        db.add(Message(user_id=uid, conversation_id=conv.id, role=Role.USER,
                       content=content, status=MessageStatus.COMPLETED))
        db.commit()
    body = privacy_client(db, _uid(a)).get("/api/v1/privacy/export").json()
    assert body["profile"]["email"] == a["email"]
    assert [c["title"] for c in body["conversations"]] == ["Alpha conv"]
    assert "beta-only content" not in str(body)
    assert "Beta conv" not in str(body)


def test_dsr_list_only_own(client, db, user_factory):
    a = user_factory("p2-la@tollma.ai")
    b = user_factory("p2-lb@tollma.ai")
    pa, pb = privacy_client(db, _uid(a)), privacy_client(db, _uid(b))
    _submit(pa, "access")
    _submit(pa, "portability")
    _submit(pb, "access")
    assert len(pa.get("/api/v1/privacy/dsr").json()) == 2
    assert len(pb.get("/api/v1/privacy/dsr").json()) == 1
