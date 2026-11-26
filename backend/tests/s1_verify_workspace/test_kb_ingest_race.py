"""Workspace cell: KB concurrent duplicate ingest (content race).

Serial duplicate-adopt is covered (``test_kb_phase4``); the race is not:
two concurrent uploads of identical bytes (distinct idempotency keys) must
yield exactly ONE document — the loser takes the documented
``ConflictError("duplicate ingest (race); retry")`` path, and a retry then
adopts the winner's row (zero new rows, same document/job ids).
"""

from __future__ import annotations

import threading
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.kb import service as kb_service
from tollms.core.exceptions import ConflictError
from tollms.models.kb import KbDocument
from tollms.models.user import User


def _user(db) -> uuid.UUID:
    user = User(email=f"kbrace-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    return user.id


def _model(client, db, uid, key) -> dict:
    user = db.get(User, uuid.UUID(uid) if isinstance(uid, str) else uid)
    from tollms.models.user import PlatformRole

    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": 8, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


def test_concurrent_duplicate_upload_single_document(db, client,
                                                    user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid, key=f"kb-race-{uuid.uuid4().hex[:8]}")
    r = client.post("/api/v1/kb", json={"name": "race-kb",
                                        "embedding_model_id": model["id"]})
    assert r.status_code == 201, r.text
    kb_id = uuid.UUID(r.json()["id"])
    owner = uuid.UUID(uid)
    data = b"identical race bytes"

    maker = sessionmaker(bind=db.get_bind())
    outcomes: dict = {}
    lock = threading.Lock()

    def _upload(slot: str):
        session = maker()
        try:
            out = kb_service.upload_document(
                session, kb_id, filename="race.txt", mime="text/plain",
                data=data, user_id=owner)
            with lock:
                outcomes[slot] = ("ok", out)
        except ConflictError as exc:
            with lock:
                outcomes[slot] = ("race-retry", str(exc))
        finally:
            session.close()

    threads = [threading.Thread(target=_upload, args=(f"t{i}",))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["t0", "t1"]
    kinds = sorted(k for k, _ in outcomes.values())
    assert kinds == ["ok", "race-retry"], outcomes
    winner = next(v for k, v in outcomes.values() if k == "ok")
    loser_msg = next(v for k, v in outcomes.values() if k == "race-retry")
    assert "duplicate ingest (race); retry" in loser_msg
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(KbDocument)) == 1

    # Retry adopts the winner: same document + job, zero new rows.
    n_docs = db.scalar(select(func.count()).select_from(KbDocument))
    retry = kb_service.upload_document(
        db, kb_id, filename="race.txt", mime="text/plain",
        data=data, user_id=owner)
    assert retry["document_id"] == winner["document_id"]
    assert retry["job_id"] == winner["job_id"]
    assert db.scalar(select(func.count()).select_from(KbDocument)) == n_docs
