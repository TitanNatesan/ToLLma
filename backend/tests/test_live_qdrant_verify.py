"""Live Qdrant + real fastembed verification (NOT hermetic).

Run (from backend/):
  TOLLMS_TEST_DB=tollms_test_live2 VALKEY_DB=12 POSTGRES_HOST=localhost \\
  VALKEY_HOST=localhost QDRANT_URL=http://localhost:6333 \\
  .venv/bin/pytest tests/test_live_qdrant_verify.py -s

Covers, all against REAL Qdrant + REAL vectors (fastembed):
1. collection create (model dims), upsert, search, tenant filtering,
   deletion, read-back through HttpQdrantStore.
2. cross-tenant isolation via kb_service.retrieve_test with REAL PG rows.
3. embedding migration + rollback live (PG mapping/migration rows + Qdrant).

Module SKIP (=BLOCKED verdict) when Qdrant or the fastembed venv is missing.
"""

import asyncio
import json
import os
import subprocess
import uuid

import httpx
import pytest
from sqlalchemy import func, select

QDRANT = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")
LIVE_PY = "/tmp/opencode/venv-live/bin/python"
CACHE_DIR = "/tmp/fastembed_cache"
SMALL = "BAAI/bge-small-en-v1.5"  # 384d
BASE = "BAAI/bge-base-en-v1.5"  # 768d

_cache: dict[tuple[str, str], list[float]] = {}


def _probe() -> str | None:
    from tollms.services.kb.qdrant_store import qdrant_status

    if not (os.path.exists(LIVE_PY) and os.path.isdir(CACHE_DIR)):
        return "no fastembed venv/cache"
    st = qdrant_status(base_url=QDRANT)
    if not st.get("reachable"):
        return f"qdrant unreachable at {QDRANT}"
    return None


BLOCKED = _probe()
pytestmark = pytest.mark.skipif(BLOCKED is not None, reason=BLOCKED or "")

from tollms.api.kb import service as kb_service  # noqa: E402
from tollms.api.kb.schemas import MigrationStartIn  # noqa: E402
from tollms.models.embedding_mappings import (  # noqa: E402
    KbChunkEmbedding,
    KbEmbeddingMigration,
)
from tollms.models.kb import KbChunk, KbDocument  # noqa: E402
from tollms.models.user import PlatformRole, User  # noqa: E402
from tollms.services.embedding_mappings import mapping as MH  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from tollms.services.kb.qdrant_store import (  # noqa: E402
    HttpQdrantStore,
    collection_name,
)
from tollms.core.exceptions import ValidationError  # noqa: E402


def live_embed(texts: list[str], model: str = SMALL) -> list[list[float]]:
    """REAL vectors via the fastembed venv (subprocess: backend venv lacks it)."""
    missing = [t for t in texts if (model, t) not in _cache]
    if missing:
        payload = json.dumps({"texts": missing, "model": model})
        code = (
            "import json,sys; "
            "from fastembed import TextEmbedding; "
            "p=json.load(sys.stdin); "
            "e=TextEmbedding(p['model']); "
            "print(json.dumps([list(map(float,v)) for v in e.embed(p['texts'])]))"
        )
        env = dict(os.environ, FASTEMBED_CACHE_DIR=CACHE_DIR)
        r = subprocess.run([LIVE_PY, "-c", code], input=payload,
                           capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, f"fastembed failed: {r.stderr[-500:]}"
        for t, v in zip(missing, json.loads(r.stdout)):
            _cache[(model, t)] = v
    return [_cache[(model, t)] for t in texts]


def qdrant_count(name: str) -> int:
    r = httpx.Client(timeout=10.0).post(
        f"{QDRANT}/collections/{name}/points/count", json={})
    assert r.status_code == 200, r.text
    return int(r.json()["result"]["count"])


def qdrant_config(name: str) -> dict:
    r = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{name}")
    assert r.status_code == 200, r.text
    return r.json()["result"]["config"]["params"]["vectors"]


def drop_collection(name: str) -> None:
    httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{name}")


def _promote_admin(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _model(client, db, uid, key: str, dims: int) -> dict:
    _promote_admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": dims, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


def _kb(client, model_id: str, name: str) -> dict:
    r = client.post("/api/v1/kb",
                    json={"name": name, "embedding_model_id": model_id})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id: str) -> dict:
    files = {"file": ("doc.txt", b"live verification doc body", "text/plain")}
    r = client.post(f"/api/v1/kb/{kb_id}/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()


def _chunks(db, kb_id: str, texts: list[str]) -> tuple[list[KbChunk], KbDocument]:
    doc = db.scalar(select(KbDocument).where(KbDocument.kb_id == uuid.UUID(kb_id)))
    assert doc is not None
    doc.status = "ready"
    rows = [KbChunk(doc_id=doc.id, chunk_no=i, chars=t, token_count=len(t.split()))
            for i, t in enumerate(texts)]
    db.add_all(rows)
    db.commit()
    return rows, doc


def _index_chunks(db, store: HttpQdrantStore, model: SimpleNamespace,
                  collection: str, tenant: dict[str, str], kb_id: str,
                  chunks: list[KbChunk], texts: list[str], model_name: str,
                  model_uuid: uuid.UUID) -> list:
    vecs = live_embed(texts, model_name)
    rows = [MH.queue_mapping(db, KbChunkEmbedding, ref_id=c.id,
                             model_id=model_uuid, collection_name=collection)
            for c in chunks]
    db.commit()
    pts = [{"id": str(r.point_id), "vector": v,
            "payload": {"org_id": tenant["org_id"], "user_id": tenant["user_id"],
                        "kb_id": kb_id, "doc_id": str(c.doc_id),
                        "chunk_id": str(c.id),
                        "embedding_model_id": model.model_key}}
           for r, c, v in zip(rows, chunks, vecs)]
    n = asyncio.run(store.upsert(collection, pts))
    assert n == len(pts)
    for r in rows:
        MH.mark_indexed(db, r)
    db.commit()
    return rows


# --- 1. collection lifecycle -------------------------------------------------

def test_live_collection_lifecycle() -> None:
    store = HttpQdrantStore(base_url=QDRANT)
    key = f"live384{uuid.uuid4().hex[:8]}"
    model = SimpleNamespace(model_key=key, dimensions=384, metric="cosine")
    name = store.ensure_collection(model)
    assert name == collection_name(key) == f"kb_chunks__{key}"
    cfg = qdrant_config(name)
    print(f"\nLIVE collection={name} size={cfg['size']} distance={cfg['distance']}")
    assert cfg["size"] == 384 and cfg["distance"] == "Cosine"

    tenant = {"user_id": "u-live-a", "org_id": ""}
    texts = ["toll bridge alpha passage", "harbor ferry beta passage",
             "tunnel gamma passage"]
    vecs = live_embed(texts, SMALL)
    print(f"LIVE embed model={SMALL} dims={len(vecs[0])} n={len(vecs)}")
    assert all(len(v) == 384 for v in vecs)
    pids = [str(uuid.uuid4()) for _ in vecs]
    pts = [{"id": pids[i], "vector": v,
            "payload": {**tenant, "kb_id": "kb", "doc_id": "d",
                        "chunk_id": f"c{i}", "embedding_model_id": key}}
           for i, v in enumerate(vecs)]
    assert asyncio.run(store.upsert(name, pts)) == 3
    assert qdrant_count(name) == 3
    print("LIVE upsert=3 count=3")

    q = live_embed(["toll bridge alpha"], SMALL)[0]
    res = asyncio.run(store.search(
        name, q, model=model, tenant=tenant,
        allowed_ids={"c0", "c1", "c2"}, top_k=5))
    print(f"LIVE search hits={[(p.payload['chunk_id'], round(p.score, 3)) for p in res.points]}")
    assert res.points and res.points[0].payload["chunk_id"] == "c0"

    narrow = asyncio.run(store.search(
        name, q, model=model, tenant=tenant, allowed_ids={"c2"}, top_k=5))
    assert [p.payload["chunk_id"] for p in narrow.points] == ["c2"]
    print("LIVE tenant+allowlist filter ok (narrowed to c2)")

    other_tenant = asyncio.run(store.search(
        name, q, model=model, tenant={"user_id": "u-live-B", "org_id": ""},
        allowed_ids={"c0"}, top_k=5))
    assert other_tenant.points == []
    print("LIVE foreign-tenant predicate returns zero points")

    bad = live_embed(["x"], BASE)[0]
    assert len(bad) == 768
    with pytest.raises(ValidationError):
        asyncio.run(store.search(
            name, bad, model=model, tenant=tenant,
            allowed_ids={"c0"}, top_k=5))
    print("LIVE cross-space 768d query refused (422)")

    assert asyncio.run(store.point_exists(name, pids[0])) is True
    asyncio.run(store.delete_points(name, [pids[0]]))
    assert asyncio.run(store.point_exists(name, pids[0])) is False
    assert qdrant_count(name) == 2
    print("LIVE delete + read-back ok, remaining=2")
    drop_collection(name)
    print("VERIFIED item 1: dims=384, upserted=3, searched/filtered/deleted/read-back ok")


# --- 2. cross-tenant isolation (real PG rows + real Qdrant) ------------------

def test_live_cross_tenant_isolation(client, db, user_factory) -> None:
    store = HttpQdrantStore(base_url=QDRANT)
    tag = uuid.uuid4().hex[:8]
    small_key = f"livesmall{tag}"
    small = _model(client, db, user_factory()["id"], small_key, 384)
    kb_a = _kb(client, small["id"], f"kb-live-a-{tag}")
    owner_a = kb_a["owner_user_id"]
    _upload(client, kb_a["id"])
    user_factory(email=f"b-{tag}@tollma.ai")
    kb_b = _kb(client, small["id"], f"kb-live-b-{tag}")
    owner_b = kb_b["owner_user_id"]
    assert owner_a != owner_b

    texts_a = ["toll bridge alpha crossing the wide river channel",
               "toll plaza alpha rates for heavy trucks"]
    texts_b = ["harbor bravo lighthouse beacon at midnight",
               "bravo shipyard cranes loading cargo"]
    chunks_a, _ = _chunks(db, kb_a["id"], texts_a)
    _upload(client, kb_b["id"])
    chunks_b, _ = _chunks(db, kb_b["id"], texts_b)

    model = SimpleNamespace.from_mapping(
        {"model_key": small_key, "dimensions": 384})
    name = store.ensure_collection(model)
    assert qdrant_config(name)["size"] == 384
    _index_chunks(db, store, model, name,
                  {"user_id": owner_a, "org_id": ""}, kb_a["id"],
                  chunks_a, texts_a, SMALL, uuid.UUID(small["id"]))
    _index_chunks(db, store, model, name,
                  {"user_id": owner_b, "org_id": ""}, kb_b["id"],
                  chunks_b, texts_b, SMALL, uuid.UUID(small["id"]))
    assert qdrant_count(name) == 4
    print(f"\nLIVE isolation: collection={name} points=4 (A=2,B=2) dims=384")

    async def live_q(texts: list[str]) -> list[list[float]]:
        return live_embed(texts, SMALL)

    import tollms.api.kb.service as _svc
    real_embed = _svc._default_embed_query

    async def q_a(_q: str) -> list[float]:
        return (await live_q(["toll bridge alpha river crossing"]))[0]

    out_a = kb_service.retrieve_test(
        db, uuid.UUID(kb_a["id"]), uuid.UUID(owner_a),
        query="toll bridge alpha river", store=store, embed_query=q_a)
    got_a = [c["chunk_id"] for c in out_a["citations"]]
    blob_a = json.dumps(out_a["citations"])
    print(f"LIVE as-A citations={got_a} model={out_a['model_key']}")
    assert set(got_a) <= {str(c.id) for c in chunks_a} and got_a
    assert "bravo" not in blob_a.lower() and "harbor" not in blob_a.lower()
    assert all("alpha" in (c["text"] or "") or "toll" in (c["text"] or "")
               for c in out_a["citations"])

    async def q_b(_q: str) -> list[float]:
        return (await live_q(["harbor bravo lighthouse"]))[0]

    out_b = kb_service.retrieve_test(
        db, uuid.UUID(kb_b["id"]), uuid.UUID(owner_b),
        query="harbor bravo lighthouse", store=store, embed_query=q_b)
    got_b = [c["chunk_id"] for c in out_b["citations"]]
    print(f"LIVE as-B citations={got_b} model={out_b['model_key']}")
    assert set(got_b) <= {str(c.id) for c in chunks_b} and got_b
    assert "alpha" not in json.dumps(out_b["citations"]).lower()

    assert real_embed is not None  # production seam untouched
    drop_collection(name)
    print("VERIFIED item 2: A sees 0 B points + 0 B text; B sees 0 A text")


# --- 3. migration + rollback live -------------------------------------------

def test_live_migration_rollback(client, db, user_factory) -> None:
    store = HttpQdrantStore(base_url=QDRANT)
    tag = uuid.uuid4().hex[:8]
    s_key, b_key = f"livemig384{tag}", f"livemig768{tag}"
    uid = user_factory()["id"]
    s_mod = _model(client, db, uid, s_key, 384)
    b_mod = _model(client, db, uid, b_key, 768)
    kb = _kb(client, s_mod["id"], f"kb-live-mig-{tag}")
    kb_id, owner = uuid.UUID(kb["id"]), uuid.UUID(kb["owner_user_id"])
    texts = ["migration passage one about bridges",
             "migration passage two about tunnels",
             "migration passage three about ferries"]
    _upload(client, kb["id"])
    chunks, _ = _chunks(db, kb["id"], texts)

    s_info = SimpleNamespace.from_mapping(
        {"model_key": s_key, "dimensions": 384})
    b_info = SimpleNamespace.from_mapping(
        {"model_key": b_key, "dimensions": 768})
    s_col = store.ensure_collection(s_info)
    assert qdrant_config(s_col)["size"] == 384
    _index_chunks(db, store, s_info, s_col,
                  {"user_id": str(owner), "org_id": ""}, kb["id"],
                  chunks, texts, SMALL, uuid.UUID(s_mod["id"]))
    n_pg = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == uuid.UUID(s_mod["id"]),
        KbChunkEmbedding.indexing_status == "indexed"))
    assert n_pg == 3 and qdrant_count(s_col) == 3
    print(f"\nLIVE mig step1 baseline: {s_col} qdrant=3 pg-indexed=3 dims=384")

    mig = kb_service.start_migration(
        db, kb_id, MigrationStartIn(to_model_id=uuid.UUID(b_mod["id"])), owner)
    assert mig["state"] == "in_progress" and mig["dual_write"] is True
    assert mig["total_chunks"] == 3
    print(f"LIVE mig step2 started: state={mig['state']} dual_write=True total=3")

    b_col = store.ensure_collection(b_info)
    assert qdrant_config(b_col)["size"] == 768
    _index_chunks(db, store, b_info, b_col,
                  {"user_id": str(owner), "org_id": ""}, kb["id"],
                  chunks, texts, BASE, uuid.UUID(b_mod["id"]))
    n_new = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == uuid.UUID(b_mod["id"]),
        KbChunkEmbedding.indexing_status == "indexed"))
    assert n_new == 3 and qdrant_count(b_col) == 3
    print(f"LIVE mig step3 dual-write: {b_col} qdrant=3 pg-indexed=3 dims=768")

    async def q_new(_q: str) -> list[float]:
        return live_embed(["migration passage bridges"], BASE)[0]

    cut = kb_service.cutover_migration(db, kb_id, owner)
    assert cut["state"] == "cut_over" and cut["validation"]["count_ok"] is True
    assert client.get(f"/api/v1/kb/{kb['id']}").json()["embedding_model_id"] \
        == b_mod["id"]
    stale = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == uuid.UUID(s_mod["id"]),
        KbChunkEmbedding.indexing_status == "stale"))
    assert stale == 3
    probed = kb_service.retrieve_test(
        db, kb_id, owner, query="migration passage bridges",
        store=store, embed_query=q_new)
    assert probed["model_key"] == b_key and probed["citations"]
    print(f"LIVE mig step4 cutover: read-pin={b_key} old=stalex3 "
          f"retrieve(model={probed['model_key']},n={len(probed['citations'])}) ok")

    rb = kb_service.rollback_migration(db, kb_id, owner)
    assert rb["state"] == "rolled_back"
    assert client.get(f"/api/v1/kb/{kb['id']}").json()["embedding_model_id"] \
        == s_mod["id"]
    live_old = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == uuid.UUID(s_mod["id"]),
        KbChunkEmbedding.indexing_status == "indexed"))
    new_stale = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == uuid.UUID(b_mod["id"]),
        KbChunkEmbedding.indexing_status == "stale"))
    assert (live_old, new_stale) == (3, 3)

    async def q_old(_q: str) -> list[float]:
        return live_embed(["migration passage bridges"], SMALL)[0]

    probed_old = kb_service.retrieve_test(
        db, kb_id, owner, query="migration passage bridges",
        store=store, embed_query=q_old)
    assert probed_old["model_key"] == s_key and probed_old["citations"]
    print(f"LIVE mig step5 rollback: read-pin={s_key} "
          f"(indexed=3/stale=3) retrieve(model={probed_old['model_key']}) ok")

    rows = db.scalars(select(KbEmbeddingMigration)).all()
    assert rows and rows[-1].state == "rolled_back"
    ret = kb_service.retire_migration(db, kb_id, owner)
    assert ret["state"] == "retired"
    r = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{b_col}")
    assert r.status_code == 404, r.text
    remain = db.scalar(select(func.count(KbChunkEmbedding.id)))
    assert remain == 3  # only the rolled-back-to rows survive
    print(f"LIVE mig step6 retire: state=retired {b_col} dropped(404) pg-rows=3")
    drop_collection(s_col)
    print("VERIFIED item 3: index(384)->dual-write(768)->cutover->rollback->retire, "
          "counts 3/3 at each step")
