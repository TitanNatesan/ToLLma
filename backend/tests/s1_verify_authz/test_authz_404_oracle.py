"""404-oracle per surface (AUTHZ gap: 404 oracle on KB/memory/traces/tools).

Cross-tenant reads must be 404 (never 403, never data): KBs, memory facts,
traces, and tools. Lists must exclude foreign rows; random UUIDs 404.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ._helpers import mkuser


def _admin(db: Session, uid: str) -> None:
    from tollms.models.user import PlatformRole, User

    user = db.get(User, uuid.UUID(uid))
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _emb_model(client: TestClient, db: Session, uid: str) -> dict:
    _admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": f"e-{uuid.uuid4().hex[:8]}",
                          "provider": "local", "dimensions": 8, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


def test_kb_cross_user_404_and_list_scoped(
    client: TestClient, db: Session, user_factory,
) -> None:
    uid = user_factory("kb-owner@tollma.ai")["id"]
    model = _emb_model(client, db, uid)
    kb = client.post("/api/v1/kb", json={
        "name": "secret-kb", "embedding_model_id": model["id"]}).json()
    intruder = mkuser("kb-intruder")
    assert intruder.get(f"/api/v1/kb/{kb['id']}").status_code == 404
    assert intruder.patch(f"/api/v1/kb/{kb['id']}",
                          json={"retrieval_config": {"top_k": 1}}).status_code == 404
    assert intruder.delete(f"/api/v1/kb/{kb['id']}").status_code == 404
    assert intruder.get(f"/api/v1/kb/{kb['id']}/retrieval-config").status_code == 404
    ids = [row["id"] for row in intruder.get("/api/v1/kb").json()]
    assert kb["id"] not in ids
    assert intruder.get(f"/api/v1/kb/{uuid.uuid4()}").status_code == 404
    assert client.get(f"/api/v1/kb/{kb['id']}").status_code == 200  # owner fine


def test_memory_cross_user_404_and_list_scoped(
    client: TestClient, db: Session, user_factory,
) -> None:
    uid = user_factory("mem-owner@tollma.ai")["id"]
    fact = client.post("/api/v1/memory", json={
        "scope_type": "user", "scope_id": uid,
        "content": "owner secret", "consent": True}).json()
    intruder = mkuser("mem-intruder")
    intruder_id = intruder.get("/auth/me").json()["id"]
    assert intruder.get(f"/api/v1/memory/{fact['id']}").status_code == 404
    assert intruder.delete(f"/api/v1/memory/{fact['id']}").status_code == 404
    own = intruder.get("/api/v1/memory", params={
        "scope_type": "user", "scope_id": intruder_id}).json()
    assert fact["id"] not in [row["id"] for row in own]
    victim = client.get("/api/v1/memory", params={
        "scope_type": "user", "scope_id": uid}).json()
    assert fact["id"] in [row["id"] for row in victim]
    assert intruder.post(f"/api/v1/memory/{fact['id']}/correct",
                         json={"content": "hijacked"}).status_code == 404
    assert client.get(f"/api/v1/memory/{fact['id']}").status_code == 200


def test_traces_cross_user_404(
    client: TestClient, db: Session, user_factory,
) -> None:
    from tollms.models.tracing import Trace

    uid = user_factory("tr-owner@tollma.ai")["id"]
    row = Trace(trace_id=f"tr_{uuid.uuid4().hex[:16]}", scope_type="user",
                scope_id=uuid.UUID(uid), root_kind="chat", status="succeeded")
    db.add(row)
    db.commit()
    intruder = mkuser("tr-intruder")
    assert intruder.get(f"/api/v1/traces/{row.trace_id}",
                        params={"scope_type": "user"}).status_code == 404
    mine = client.get("/api/v1/traces", params={"scope_type": "user"}).json()
    assert row.trace_id in [t["trace_id"] for t in mine["items"]]
    theirs = intruder.get("/api/v1/traces", params={"scope_type": "user"}).json()
    assert row.trace_id not in [t["trace_id"] for t in theirs["items"]]
    r = intruder.get(f"/api/v1/traces/{row.trace_id}",
                     params={"scope_type": "user", "scope_id": uid})
    assert r.status_code == 404, r.text


def test_tools_cross_user_404_and_list_scoped(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory("tool-owner@tollma.ai")
    tool = client.post("/api/v1/tools", json={
        "name": f"tool-{uuid.uuid4().hex[:6]}", "kind": "http",
        "schema": {"type": "object"}})
    assert tool.status_code == 201, tool.text
    tid = tool.json()["id"]
    intruder = mkuser("tool-intruder")
    assert intruder.get(f"/api/v1/tools/{tid}").status_code == 404
    assert intruder.patch(f"/api/v1/tools/{tid}", json={"timeout_s": 5}).status_code == 404
    assert intruder.delete(f"/api/v1/tools/{tid}").status_code == 404
    ids = [row["id"] for row in intruder.get("/api/v1/tools").json()]
    assert tid not in ids
    assert client.get(f"/api/v1/tools/{tid}").status_code == 200
