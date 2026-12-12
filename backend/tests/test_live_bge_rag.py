"""LIVE RAG battery: real bge-small-en-v1.5 + real Qdrant + real OCR (gated).

Run ONLY inside the compose network (tollms-backend container), serially,
on a quiet box (single-worker CPU embd, no concurrent suites):

  docker exec -e TOLLMS_TEST_DB=tollms_test_flex2 -e VALKEY_DB=12 \
    -e TOLLMS_LIVE_RAG=1 tollms-backend \
    python -m pytest tests/test_live_bge_rag.py -q -p no:cacheprovider

Gates: TOLLMS_LIVE_RAG=1 + INTERNAL_EMBED_TOKEN + embd /ready 200 +
Qdrant reachable. Otherwise every test SKIPs (BLOCKED verdict, never fail).

Covers: text-PDF ingest -> 384d -> retrieve + citations; scanned-PDF via
live PaddleOCR -> embed -> retrieve; query-kind vs doc-kind sanity; model
consistency ingest-vs-query; affected-collections on the mgmt status
endpoint; migration plan + cross-space refusal + rollback; minilm switch
roundtrip with behavioral restore; live security codes (401/422/404);
benchmark timings as measured evidence (dims asserted, latencies printed).

Active-model ground truth is BEHAVIORAL (which key embeds 200), never
``/v1/status`` model_id (see test_live_status_model_id_matches_behavior).

Cleanup: every RAG test deletes its own Qdrant points afterwards and drops
test-created collections only when they did not pre-exist. The isolated PG
test DB is dropped by the operator after the run.
"""

import asyncio
import math
import os
import uuid

import httpx
import pytest
from fpdf import FPDF
from sqlalchemy import select

from tollms.api.kb import service as kb_service
from tollms.models.embedding_mappings import KbChunkEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import KbChunk, KbDocument
from tollms.models.user import PlatformRole, User
from tollms.services.kb.qdrant_store import HttpQdrantStore
from tollms.services.ocr.client import OcrClient

BGE_KEY = "baai-bge-small-en-v1.5"          # canonical key per _registry_key_for (keeps dots)
BGE_DEPLOY = "BAAI/bge-small-en-v1.5"       # raw embd deployment id
MINILM_DEPLOY = ("sentence-transformers/"
                 "paraphrase-multilingual-MiniLM-L12-v2")
QWEN_DEPLOY = "Qwen/Qwen3-VL-Embedding-2B"

BASE = "http://embd:8002"
QDRANT = "http://qdrant:6333"


def _gate() -> tuple[str, list[str]]:
    """Live preconditions or pytest.skip (BLOCKED, never fail)."""
    if os.environ.get("TOLLMS_LIVE_RAG") != "1":
        pytest.skip("needs TOLLMS_LIVE_RAG=1 inside the compose network")
    token = os.environ.get("INTERNAL_EMBED_TOKEN")
    if not token:
        pytest.skip("INTERNAL_EMBED_TOKEN missing (server-side only)")
    try:
        r = httpx.get(f"{BASE}/ready", timeout=10)
        if r.status_code != 200:
            pytest.skip(f"embd not ready: {r.status_code} {r.text[:120]}")
        q = httpx.get(f"{QDRANT}/collections", timeout=10)
        if q.status_code != 200:
            pytest.skip("qdrant unreachable")
        pre = [c["name"] for c in q.json()["result"]["collections"]]
    except Exception as exc:
        pytest.skip(f"live backends unreachable: {exc}")
    return token, pre


@pytest.fixture()
def live():
    return _gate()


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _embed(token: str, model: str | None, texts: list[str],
                 kind: str = "document") -> httpx.Response:
    """Correct wire contract: singular ``input`` (EmbeddingsIn)."""
    body: dict = {"input": texts, "kind": kind}
    if model is not None:
        body["model"] = model
    async with httpx.AsyncClient(base_url=BASE, timeout=120.0) as c:
        return await c.post("/v1/embeddings", json=body,
                            headers=_headers(token))


async def _active_key(token: str) -> str | None:
    """Behavioral ground truth: which deployment id embeds 200."""
    for key in (BGE_DEPLOY, MINILM_DEPLOY):
        r = await _embed(token, key, ["probe"])
        if r.status_code == 200:
            return key
    return None


def _promote_admin(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _model_row(db, key=BGE_KEY, dims=384, deploy=BGE_DEPLOY):
    row = EmbeddingModel(model_key=key, provider="local", dimensions=dims,
                         status="active", deployment_ref=deploy,
                         modalities=["text"], scope="platform")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _kb(client, model_id, name):
    r = client.post("/api/v1/kb", json={"name": name,
                                        "embedding_model_id": model_id})
    assert r.status_code == 201, r.text
    return r.json()


def _make_text_pdf(marker: str) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.set_font("Helvetica", size=12)
    for page in range(3):
        pdf.add_page()
        for i in range(25):
            pdf.multi_cell(w=0, h=8,
                           text=f"Toll bridge section {page}-{i}: {marker} "
                           "spans the harbor channel at dusk. ",
                           new_x="LMARGIN", new_y="NEXT")
    out = pdf.output()
    return bytes(out)


def _upload(client, kb_id, content: bytes, filename: str, mime: str):
    r = client.post(f"/api/v1/kb/{kb_id}/documents",
                    files={"file": (filename, content, mime)})
    assert r.status_code == 202, r.text
    return r.json()


def _injected_batch(token: str, deploy_id: str, kind: str):
    async def _embed_fn(texts: list[str]) -> list[list[float]]:
        r = await _embed(token, deploy_id, texts, kind=kind)
        assert r.status_code == 200, r.text[:300]
        return r.json()["embeddings"]
    return _embed_fn


def _injected_query(token: str, deploy_id: str):
    async def _embed_fn(query: str) -> list[float]:
        r = await _embed(token, deploy_id, [query], kind="query")
        assert r.status_code == 200, r.text[:300]
        return r.json()["embeddings"][0]
    return _embed_fn


def _cleanup_doc(db, doc_id: str, pre_existing: list[str]) -> None:
    rows = db.scalars(select(KbChunkEmbedding).join(
        KbChunk, KbChunkEmbedding.chunk_id == KbChunk.id).where(
        KbChunk.doc_id == uuid.UUID(doc_id))).all()
    by_coll: dict[str, list[str]] = {}
    for row in rows:
        by_coll.setdefault(row.collection_name, []).append(str(row.point_id))
    store = HttpQdrantStore()

    async def _wipe():
        for coll, pts in by_coll.items():
            await store.delete_points(coll, pts)
            if coll not in pre_existing:
                httpx.delete(f"{QDRANT}/collections/{coll}", timeout=30)
    asyncio.run(_wipe())


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


# --- direct vector contract (live embd, no PG/Qdrant) -------------------------

def test_live_direct_single_batch_kind_dims_norm(live) -> None:
    token, _pre = live
    texts = ["A woman playing with her dog on a beach at sunset.",
             "Quantum field theory renormalization group equations."]

    async def go():
        doc = await _embed(token, BGE_DEPLOY, texts, kind="document")
        assert doc.status_code == 200, doc.text[:300]
        body = doc.json()
        assert body["dimensions"] == 384 and len(body["embeddings"]) == 2
        for vec in body["embeddings"]:
            assert len(vec) == 384 and all(math.isfinite(x) for x in vec)
            assert math.isclose(sum(x * x for x in vec), 1.0, rel_tol=1e-3)
        again = (await _embed(token, BGE_DEPLOY, [texts[0]],
                              kind="document")).json()
        assert again["embeddings"][0] == body["embeddings"][0]
        q = (await _embed(token, BGE_DEPLOY, [texts[0]],
                          kind="query")).json()
        other = (await _embed(token, BGE_DEPLOY, [texts[1]],
                              kind="document")).json()
        return body, q, other
    body, q, other = asyncio.run(go())
    same = _cos(q["embeddings"][0], body["embeddings"][0])
    diff = _cos(q["embeddings"][0], other["embeddings"][0])
    assert same > diff, f"query/doc ordering broken: {same} <= {diff}"
    assert same > 0.9, f"same-text query/doc drift: {same}"


# --- default-wiring end-to-end (desired contract; exposes backend seam) -------

def test_live_default_wiring_text_pdf_rag(client, db, user_factory, live
                                          ) -> None:
    """Desired: upload text PDF -> default ingest -> retrieve + citations.

    Uses zero injections (production defaults: real OCR client, real
    backend embed path with the registry model_key, real HttpQdrantStore).
    """
    _token, pre = live
    _uid = user_factory()["id"]
    row = _model_row(db)
    kb = _kb(client, str(row.id), "live-default")
    marker = f"zephyr-harbor-{uuid.uuid4().hex[:8]}"
    up = _upload(client, kb["id"], _make_text_pdf(marker),
                 "harbor.pdf", "application/pdf")
    try:
        job = kb_service.run_ingest_job(db, uuid.UUID(up["job_id"]))
        assert job["stage"] == "done", job
        r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                        json={"query": f"harbor channel at dusk {marker}",
                              "top_k": 5})
        assert r.status_code == 200, r.text
        cites = r.json()["citations"]
        assert cites, r.json()
        assert any(marker in (c.get("text") or "") for c in cites)
        assert all(c.get("chunk_id") and c.get("doc_id") for c in cites)
    finally:
        docs = db.scalars(select(KbDocument.id).where(
            KbDocument.kb_id == uuid.UUID(kb["id"]))).all()
        for d in docs:
            _cleanup_doc(db, str(d), pre)


# --- vector-path end-to-end (correct schema; proves RAG loop) -----------------

def test_live_vector_path_text_pdf_rag(client, db, user_factory, live
                                       ) -> None:
    token, pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    uid = user_factory()["id"]
    row = _model_row(db)
    kb = _kb(client, str(row.id), "live-vector")
    marker = f"quay-lantern-{uuid.uuid4().hex[:8]}"
    up = _upload(client, kb["id"], _make_text_pdf(marker),
                 "quay.pdf", "application/pdf")
    try:
        job = kb_service.run_ingest_job(
            db, uuid.UUID(up["job_id"]),
            embed=_injected_batch(token, BGE_DEPLOY, "document"),
            store=HttpQdrantStore())
        assert job["stage"] == "done", job
        out = kb_service.retrieve_test(
            db, uuid.UUID(kb["id"]), uuid.UUID(uid),
            query=f"harbor channel at dusk {marker}",
            store=HttpQdrantStore(),
            embed_query=_injected_query(token, BGE_DEPLOY))
        assert out["citations"], out
        assert any(marker in (c.get("text") or "")
                   for c in out["citations"]), out

        async def consistency():
            doc_v = (await _embed(token, BGE_DEPLOY, [marker],
                                  kind="document")).json()["embeddings"][0]
            q_v = (await _embed(token, BGE_DEPLOY, [marker],
                                kind="query")).json()["embeddings"][0]
            return _cos(doc_v, q_v)
        assert asyncio.run(consistency()) > 0.9
    finally:
        docs = db.scalars(select(KbDocument.id).where(
            KbDocument.kb_id == uuid.UUID(kb["id"]))).all()
        for d in docs:
            _cleanup_doc(db, str(d), pre)


# --- scanned PDF via live PaddleOCR ------------------------------------------

def test_live_scanned_pdf_ocr_rag(client, db, user_factory, live) -> None:
    token, pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    from pathlib import Path
    fix = (Path(__file__).parent / "fixtures" / "scanned_prose.pdf")
    assert fix.exists(), "scanned fixture missing"
    uid = user_factory()["id"]
    row = _model_row(db)
    kb = _kb(client, str(row.id), "live-scan")
    up = _upload(client, kb["id"], fix.read_bytes(),
                 "scanned_prose.pdf", "application/pdf")
    try:
        job = kb_service.run_ingest_job(
            db, uuid.UUID(up["job_id"]),
            embed=_injected_batch(token, BGE_DEPLOY, "document"),
            store=HttpQdrantStore(),
            extraction_service=OcrClient())
        assert job["stage"] == "done", job
        chunks = db.scalars(select(KbChunk.chars).join(
            KbDocument, KbChunk.doc_id == KbDocument.id).where(
            KbDocument.kb_id == uuid.UUID(kb["id"]))).all()
        assert chunks and sum(len(c) for c in chunks) > 100, chunks
        out = kb_service.retrieve_test(
            db, uuid.UUID(kb["id"]), uuid.UUID(uid),
            query=" ".join(chunks[0].split()[:12]),
            store=HttpQdrantStore(),
            embed_query=_injected_query(token, BGE_DEPLOY))
        assert out["citations"], out
    finally:
        docs = db.scalars(select(KbDocument.id).where(
            KbDocument.kb_id == uuid.UUID(kb["id"]))).all()
        for d in docs:
            _cleanup_doc(db, str(d), pre)


# --- mgmt status affected-collections (live, no embd writes) -----------------

def test_live_status_affected_collections(client, db, user_factory, live
                                          ) -> None:
    token, _pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    uid = user_factory()["id"]
    _promote_admin(db, uid)
    row = _model_row(db)
    _kb(client, str(row.id), "live-status-kb")
    r = client.get("/api/v1/embedding-service/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["embd"]["dimensions"] == 384
    assert body["platform_default"]
    pins = {p["model_key"]: p for p in body["kb_pins"]}
    assert pins[BGE_KEY]["kb_count"] >= 1
    assert f"kb_chunks__{BGE_KEY}" in pins[BGE_KEY]["collections"]
    assert "INTERNAL_EMBED_TOKEN" not in r.text
    assert "Bearer" not in r.text


def test_live_status_model_id_matches_behavior(client, db, user_factory, live
                                               ) -> None:
    """Desired: status model_id is the key that actually embeds 200.

    Switches DIRECTLY on embd (bypasses the backend probe) so this pins
    the status view itself: after minilm is serving, status must say so.
    """
    token, _pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    _promote_admin(db, user_factory()["id"])

    async def direct_switch(model_id: str) -> None:
        async with httpx.AsyncClient(base_url=BASE, timeout=300.0) as c:
            r = await c.post("/v1/admin/switch", json={"model_id": model_id},
                             headers=_headers(token))
            assert r.status_code == 200, r.text[:300]
    try:
        asyncio.run(direct_switch(MINILM_DEPLOY))
        assert asyncio.run(_active_key(token)) == MINILM_DEPLOY
        r = client.get("/api/v1/embedding-service/status")
        assert r.status_code == 200, r.text
        claimed = r.json()["embd"]["model_id"]
        assert claimed == MINILM_DEPLOY, (
            f"status claims {claimed!r} while {MINILM_DEPLOY!r} is serving")
    finally:
        asyncio.run(direct_switch(BGE_DEPLOY))
        assert asyncio.run(_active_key(token)) == BGE_DEPLOY


# --- migration plan + cross-space refusal + rollback (no Qwen switch) --------

def test_live_migration_plan_refusal_rollback(client, db, user_factory, live
                                              ) -> None:
    token, pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    uid = user_factory()["id"]
    _promote_admin(db, uid)
    _model_row(db)
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": QWEN_DEPLOY})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["dimensions_changed"] is True, plan
    assert plan["re_embedding_needed"] is True, plan
    assert f"kb_chunks__{BGE_KEY}" in plan["affected_collections"], plan
    from types import SimpleNamespace
    store = HttpQdrantStore()
    qwen = SimpleNamespace(model_key="qwen3-vl-embedding-2b-test",
                           dimensions=2048, metric="cosine")
    coll = store.ensure_collection(qwen)
    assert coll not in pre
    try:
        vec = asyncio.run(_embed(token, BGE_DEPLOY, ["probe"],
                                 kind="document")).json()["embeddings"][0]
        assert len(vec) == 384
        with pytest.raises(Exception):
            asyncio.run(store.upsert(coll, [{
                "id": "x-refusal-probe", "vector": vec, "payload": {
                    "org_id": "", "user_id": "u", "kb_id": "k", "doc_id": "d",
                    "chunk_id": "c",
                    "embedding_model_id": "qwen3-vl-embedding-2b-test"}}]))
    finally:
        httpx.delete(f"{QDRANT}/collections/{coll}", timeout=30)
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY


# --- minilm switch roundtrip via mgmt API (behavioral restore) ---------------

def test_live_switch_minilm_roundtrip(client, db, user_factory, live
                                       ) -> None:
    token, _pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    uid = user_factory()["id"]
    _promote_admin(db, uid)
    _model_row(db)
    try:
        r = client.post("/api/v1/embedding-service/switch",
                        json={"model_id": MINILM_DEPLOY})
        assert r.status_code == 200, r.text
        assert r.json()["dimensions"] == 384
        assert asyncio.run(_active_key(token)) == MINILM_DEPLOY
        back = client.post("/api/v1/embedding-service/switch",
                           json={"model_id": BGE_DEPLOY})
        assert back.status_code == 200, back.text
        assert back.json()["dimensions"] == 384
    finally:
        if asyncio.run(_active_key(token)) != BGE_DEPLOY:
            client.post("/api/v1/embedding-service/switch",
                        json={"model_id": BGE_DEPLOY})
        assert asyncio.run(_active_key(token)) == BGE_DEPLOY


# --- live security codes ------------------------------------------------------

def test_live_security_codes(live) -> None:
    token, _pre = live

    async def go():
        out = {}
        async with httpx.AsyncClient(base_url=BASE, timeout=30.0) as c:
            out["no_token"] = (await c.post(
                "/v1/embeddings", json={"input": ["a"]})).status_code
            out["bad_token"] = (await c.post(
                "/v1/embeddings", json={"input": ["a"]},
                headers=_headers("wrong"))).status_code
            for route in ("/v1/admin/download", "/v1/admin/switch",
                          "/v1/admin/benchmark"):
                out[f"admin_no_token{route}"] = (await c.post(
                    route, json={"model_id": BGE_DEPLOY})).status_code
            out["admin_get_no_token"] = (await c.get(
                "/v1/admin/downloads")).status_code
            out["oversized"] = (await c.post(
                "/v1/embeddings", json={"input": ["t"] * 129},
                headers=_headers(token))).status_code
            out["empty"] = (await c.post(
                "/v1/embeddings", json={"input": []},
                headers=_headers(token))).status_code
            out["unknown_model"] = (await c.post(
                "/v1/embeddings",
                json={"model": "ghost", "input": ["a"]},
                headers=_headers(token))).status_code
            out["status_no_token"] = (await c.get("/v1/status")).status_code
        return out
    codes = asyncio.run(go())
    assert codes["no_token"] == 401, codes
    assert codes["bad_token"] == 401, codes
    assert all(codes[k] == 401 for k in codes if "no_token" in k), codes
    assert codes["oversized"] == 422, codes
    assert codes["empty"] == 422, codes
    assert codes["unknown_model"] == 404, codes
    assert codes["status_no_token"] == 401, codes


# --- benchmarks (measured evidence; dims asserted, latencies printed) --------

def test_live_benchmark_timings(live) -> None:
    token, _pre = live
    assert asyncio.run(_active_key(token)) == BGE_DEPLOY
    import time

    async def timed(kind, texts):
        t0 = time.perf_counter()
        r = await _embed(token, BGE_DEPLOY, texts, kind=kind)
        return (time.perf_counter() - t0) * 1000, r

    async def go():
        out = {}
        ms, res = await timed("query", ["hello world"])
        out["warm_query_ms"] = round(ms, 1)
        assert res.json()["dimensions"] == 384
        ms, _ = await timed("document", ["hello world"])
        out["warm_doc_ms"] = round(ms, 1)
        ms, res = await timed(
            "document", [f"text number {i}" for i in range(32)])
        out["batch32_ms"] = round(ms, 1)
        assert len(res.json()["embeddings"]) == 32
        t0 = time.perf_counter()
        await asyncio.gather(*[timed("query", [f"concurrent {i}"])
                               for i in range(4)])
        out["concurrency4_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return out
    numbers = asyncio.run(go())
    print(f"\nBENCH bge-small live: {numbers}")
    assert numbers["batch32_ms"] > 0
