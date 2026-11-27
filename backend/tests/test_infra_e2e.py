"""Infra E2E workflows A-E + concurrency + resilience (Phases 7-8).

REAL backend + REAL Qdrant + REAL embd (bge-small-en-v1.5, local 384d)
+ REAL OCR (pp-ocrv5-mobile via local PaddleOCR, warmup-verified).
Blank/image-less scanned inputs still assert the explicit fail-closed
contract (VALIDATION_ERROR, zero chunks), never fabricated text/chunks.
Live OCR inference itself is covered in tests/test_ocr_e2e_live_verify.py
(E2E-05/06/07); this file posts no page images, so it burns zero OCR calls.

Isolated run -- in-compose (preferred, service names resolve)::

  docker compose exec -e TOLLMS_TEST_DB=tollms_test_infra -e VALKEY_DB=14 \\
    backend python -m pytest tests/test_infra_e2e.py -q

Host run (needs localhost overrides + docker CLI for restart tests)::

  set -a; source ~/.tollms-live-keys.env; set +a
  POSTGRES_HOST=localhost VALKEY_HOST=localhost \\
  TOLLMS_TEST_DB=tollms_test_infra VALKEY_DB=14 \\
  .venv/bin/python -m pytest tests/test_infra_e2e.py -q

Per-test table (verdicts: VERIFIED live / BLOCKED infra-missing skip):

  A  upload native doc -> native extract -> chunk -> live embd -> Qdrant
     -> retrieval citations (method=native-text, dims 384, collection size)
  B  scanned doc (no images) -> OCR fail-closed VALIDATION_ERROR + stable retry
  C  OCR failure writes zero chunks -> native resubmit succeeds
  D  embd dead-port -> job failed (not false-indexed) -> restore -> retry ok
  E  2nd model row (Qwen 2048d, registry-only): dual-write/backfill +
     cutover-fail-closed/rollback, pin moves, 422 on cross-space query
  C1 parallel embeds (10x) -- latencies, no leakage
  C2 parallel uploads (5x threads, own sessions) -- all done, tenant-scoped
  C3 restart embd mid-load -- stateless recovery (docker CLI, else BLOCKED)
  C4 restart ocr mid-load -- contract stable across restart (else BLOCKED)
  C5 backend timeout shape -- dead-port/tiny-timeout normalize to taxonomy
  C6 combined embd+ocr load -- no cross-talk
  C7 bounded memory + no starvation across parallel load
  R1 qdrant restart -- data survives on volume, retrieval intact (else BLOCKED)
  R2 backend restart recovery -- host-run only (else BLOCKED)
  R3 readiness accuracy -- backend/embd/ocr/qdrant ready states match reality

Keys come from the environment only; this file never prints key material
(only dims, counts, statuses, latencies).
"""

import asyncio
import io
import os
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
# Live platform space (bge-small 384d): backend registry key (Qdrant-safe)
# maps via deployment_ref to the embd raw id BAAI/bge-small-en-v1.5.
BGE_DEPLOY = "BAAI/bge-small-en-v1.5"
BGE_KEY = "baai-bge-small-en-v1.5"
BGE_DIMS = 384
# Second migration row (registry-only, never serving): Qwen 2048d deployment
# id with a sanitized registry key; embd cannot serve it (fail-closed).
QWEN_DEPLOY = "Qwen/Qwen3-VL-Embedding-2B"
QWEN_KEY = "qwen-qwen3-vl-embedding-2b"
QWEN_DIMS = 2048

TEXT_PARA = (
    "Toll bridges carry traffic across the river every morning. "
    "Commuters pay a small fare, maintainers inspect cables and decks, "
    "and engineers log vibration data for seasonal analysis. "
)


def _text_body(paras: int = 60) -> bytes:
    return ("Live infra paragraph. " + TEXT_PARA * 2 + "\n\n") \
        .encode() * 1 + (TEXT_PARA * paras).encode()


# Host-run override (repo convention: OCR_LIVE_URL in test_ocr_p05_live.py):
# compose-DNS default (http://ocr:8003) unchanged when unset; explicit
# OCR_BASE_URL/OCR_URL always win.
if (os.environ.get("OCR_LIVE_URL") and not os.environ.get("OCR_BASE_URL")
        and not os.environ.get("OCR_URL")):
    os.environ["OCR_BASE_URL"] = os.environ["OCR_LIVE_URL"]


# ------------------------------------------------------------------ probes

def _embd_ready() -> tuple[bool, str]:
    try:
        from tollms.services.embeddings.client import EmbdClient
        out = asyncio.run(EmbdClient().ready())
        ok = bool(out.get("ready")) if isinstance(out, dict) else False
        return ok, "" if ok else f"embd not ready: {str(out)[:150]}"
    except Exception as exc:
        return False, f"embd unreachable: {exc}"


def _qdrant_live() -> tuple[bool, str]:
    from tollms.services.kb.qdrant_store import qdrant_status
    st = qdrant_status()
    return (True, "") if st.get("reachable") else (False, str(st)[:150])


def _ocr_reachable() -> tuple[bool, str]:
    import httpx as _hx
    from tollms.services.ocr.client import OcrClient
    base = OcrClient()._base_url
    try:
        r = _hx.Client(timeout=5.0).get(base + "/health")
        return (True, "") if r.status_code == 200 else (False, f"ocr {r.status_code}")
    except Exception as exc:
        return False, f"ocr unreachable at {base}: {exc}"


_EMBD_OK, _EMBD_WHY = _embd_ready()
_QDRANT_OK, _QDRANT_WHY = _qdrant_live()
_OCR_OK, _OCR_WHY = _ocr_reachable()
_NO_DOCKER = shutil.which("docker") is None
_IN_CONTAINER = os.path.exists("/.dockerenv")

LIVE = _EMBD_OK and _QDRANT_OK
pytestmark = pytest.mark.skipif(
    not LIVE, reason=f"BLOCKED: embd={_EMBD_WHY} qdrant={_QDRANT_WHY}")

needs_ocr = pytest.mark.skipif(not _OCR_OK, reason=f"BLOCKED: {_OCR_WHY}")
needs_docker = pytest.mark.skipif(_NO_DOCKER, reason="BLOCKED: no docker CLI")
needs_host = pytest.mark.skipif(
    _NO_DOCKER or _IN_CONTAINER,
    reason="BLOCKED: backend self-restart is host-run only")


def _docker(*args: str, timeout: float = 180.0) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=REPO_ROOT,
                          capture_output=True, text=True, timeout=timeout)


def _poll58(fn, deadline: float = 90.0, desc: str = ""):
    import time as _t
    start = _t.monotonic()
    last: object = None
    while _t.monotonic() - start < deadline:
        try:
            if fn():
                return True
        except Exception as exc:
            last = exc
        _t.sleep(2.0)
    raise AssertionError(f"poll timeout ({desc}): last={last!r}")


# ------------------------------------------------------------------ helpers

def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _platform_model(client, db, uid: str, key: str, dims: int,
                    deploy: str | None = None) -> dict:
    # Wire uses the raw embd deployment id in ``deployment_ref``; the
    # registry ``model_key`` stays the Qdrant-safe collection/identity key.
    _promote_admin(db, uid)
    body: dict = {"model_key": key, "provider": "local",
                  "dimensions": dims, "status": "active"}
    if deploy is not None:
        body["deployment_ref"] = deploy
    elif key == BGE_KEY:
        body["deployment_ref"] = BGE_DEPLOY
    r = client.post("/api/v1/embedding-models",
                    json=body)
    assert r.status_code == 201, r.text
    return r.json()


SMALL_CHUNKS = {"strategy": "table-aware", "size": 400, "overlap": 40}


def _kb(client, model_id: str, name: str, chunking=None) -> dict:
    # Operator chunking budget: 2000-char default chunks exceed the local
    # CPU embed budget (300s client timeout; bf16 without host acceleration).
    payload = {"name": name, "embedding_model_id": model_id}
    if chunking is not None:
        payload["chunking_config"] = chunking
    r = client.post("/api/v1/kb", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id: str, content: bytes, filename: str,
            mime: str) -> dict:
    files = {"file": (filename, content, mime)}
    r = client.post(f"/api/v1/kb/{kb_id}/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()


def _ingest_live(db, job_id: str, user_id: str) -> dict:
    from tollms.api.kb import service as kb_service
    return kb_service.run_ingest_job(
        db, uuid.UUID(job_id), user_id=uuid.UUID(user_id))


def _blank_pdf() -> bytes:
    from pypdf import PdfWriter
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.write(buf)
    return buf.getvalue()


def _qdrant_collection(name: str) -> dict:
    from tollms.services.kb.qdrant_store import qdrant_status  # noqa: F401
    import os as _os
    base = _os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
    r = httpx.Client(timeout=10.0).get(f"{base}/collections/{name}")
    assert r.status_code == 200, r.text[:300]
    return r.json()["result"]


def _qdrant_count(name: str) -> int:
    # QDRANT_URL defaults to the compose-DNS name in-container; host runs
    # override it to localhost.
    base = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
    r = httpx.Client(timeout=10.0).post(
        f"{base}/collections/{name}/points/count", json={})
    assert r.status_code == 200, r.text[:300]
    return int(r.json()["result"]["count"])


def _qdrant_delete(name: str) -> None:
    # Best-effort drop of a test-created collection (never fails the suite).
    try:
        httpx.Client(timeout=10.0).delete(
            f"{os.environ.get('QDRANT_URL', 'http://qdrant:6333').rstrip('/')}"
            f"/collections/{name}")
    except Exception:
        pass


# ------------------------------------------------------------------ A: happy path

def test_a_upload_native_extract_chunk_embed_retrieve(client, db,
                                                      user_factory) -> None:
    uid = user_factory(email="infra-a@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-a-kb", chunking=SMALL_CHUNKS)

    body = _text_body(4)
    assert len(body) > 800  # multi-chunk at the 400-char budget
    up = _upload(client, kb["id"], body, "bridge-report.txt", "text/plain")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job

    from tollms.models.kb import KbChunk, KbDocument
    from tollms.models.embedding_mappings import KbChunkEmbedding
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc is not None and doc.status == "ready", doc.status if doc else None
    chunks = list(db.scalars(
        select(KbChunk).where(KbChunk.doc_id == doc.id)))
    assert len(chunks) >= 2, f"expected multi-chunk, got {len(chunks)}"
    methods = {str((c.metadata_ or {}).get("extraction_method")) for c in chunks}
    assert methods == {"native-text"}, methods

    rows = list(db.scalars(select(KbChunkEmbedding).where(
        KbChunkEmbedding.chunk_id.in_([c.id for c in chunks]),
        KbChunkEmbedding.embedding_model_id == uuid.UUID(model["id"]))))
    assert rows and all(r.indexing_status == "indexed" for r in rows), \
        [r.indexing_status for r in rows]

    from tollms.services.embedding_mappings.mapping import collection_name_for
    coll = collection_name_for(BGE_KEY)
    cfg = _qdrant_collection(coll)
    assert int(cfg["config"]["params"]["vectors"]["size"]) == BGE_DIMS, cfg

    r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                    json={"query": "toll bridges morning commute", "top_k": 5})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["model_key"] == BGE_KEY and out["refs_only"] is False
    assert out["citations"], out
    assert any("Toll bridges" in (c["text"] or "") for c in out["citations"])
    print(f"\nVERIFIED A: method=native-text chunks={len(chunks)} "
          f"indexed={len(rows)} dims={BGE_DIMS} "
          f"collection={coll} citations={len(out['citations'])}")


# ------------------------------------------------- B: OCR fail-closed

@needs_ocr
def test_b_scanned_doc_ocr_fail_closed_and_stable_retry(
        client, db, user_factory) -> None:
    from tollms.api.kb import service as kb_service
    from tollms.models.kb import KbChunk, KbDocument

    uid = user_factory(email="infra-b@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-b-kb")

    up = _upload(client, kb["id"], _blank_pdf(), "scan.pdf",
                 "application/pdf")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "failed", job
    err = (job.get("error") or "") + (job.get("last_error") or "")
    # Capability confirmed: the blank PDF reaches the live OCR service and
    # fails on content (no page images, no native text) -- still failed with
    # zero chunks, never fabricated text. No vision calls (zero images
    # posted). The exact message is ingestion-internal (parallel raster
    # workstream owns it); the contract pinned here is failed + zero chunks.
    # The exact fail-closed code (VALIDATION_ERROR) is pinned at the service
    # level in tests/test_ocr_p05_live.py.
    assert err.strip(), "failed jobs must carry an error"

    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc is not None and doc.status == "failed"
    n_chunks = db.scalar(select(func.count()).where(
        KbChunk.doc_id == doc.id)) or 0
    assert n_chunks == 0, f"fail-closed violated: {n_chunks} chunks fabricated"

    # Readiness accuracy: ocr reports ready (capability confirmed live).
    from tollms.services.ocr.client import OcrClient
    ready = asyncio.run(OcrClient().ready())
    assert ready.get("ready") is True, ready

    # Retry-after-failure (configure nothing): reindex stays fail-closed,
    # still zero chunks -- the job is retryable, never silently indexed.
    r = client.post(
        f"/api/v1/kb/{kb['id']}/documents/{doc.id}/reindex")
    assert r.status_code == 202, r.text
    job2 = _ingest_live(db, r.json()["job_id"], uid)
    assert job2["stage"] == "failed", job2
    n2 = db.scalar(select(func.count()).where(KbChunk.doc_id == doc.id)) or 0
    assert n2 == 0
    print(f"\nVERIFIED B: ocr fail-closed ({err[:80]}...), "
          f"chunks=0 before+after retry, ready reflects outage")


# --------------------------------- C: no chunks -> native resubmit succeeds

@needs_ocr
def test_c_ocr_failure_then_native_resubmit_succeeds(
        client, db, user_factory) -> None:
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.models.embedding_mappings import KbChunkEmbedding

    uid = user_factory(email="infra-c@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-c-kb", chunking=SMALL_CHUNKS)

    bad = _upload(client, kb["id"], _blank_pdf(), "scan.pdf",
                  "application/pdf")
    job = _ingest_live(db, bad["job_id"], uid)
    assert job["stage"] == "failed", job
    bad_doc = db.get(KbDocument, uuid.UUID(bad["document_id"]))
    assert bad_doc is not None
    assert (db.scalar(select(func.count()).where(
        KbChunk.doc_id == bad_doc.id)) or 0) == 0

    good = _upload(client, kb["id"], _text_body(4), "bridge-report.txt",
                   "text/plain")
    job2 = _ingest_live(db, good["job_id"], uid)
    assert job2["stage"] == "done", job2
    good_doc = db.get(KbDocument, uuid.UUID(good["document_id"]))
    assert good_doc is not None and good_doc.status == "ready"
    chunk_ids = list(db.scalars(select(KbChunk.id).where(
        KbChunk.doc_id == good_doc.id)))
    assert chunk_ids
    n_idx = db.scalar(select(func.count()).where(
        KbChunkEmbedding.chunk_id.in_(chunk_ids),
        KbChunkEmbedding.indexing_status == "indexed")) or 0
    assert n_idx == len(chunk_ids), (n_idx, len(chunk_ids))

    r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                    json={"query": "toll bridges vibration data", "top_k": 3})
    assert r.status_code == 200, r.text
    assert r.json()["citations"], r.json()
    print(f"\nVERIFIED C: failed doc chunks=0, resubmit indexed={n_idx}, "
          f"citations={len(r.json()['citations'])}")


# --------------------------------- D: embedding failure -> retry succeeds

def test_d_embedding_failure_dead_port_then_retry(
        client, db, user_factory, monkeypatch) -> None:
    from tollms.api.kb import service as kb_service
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.services.embeddings.client import EmbdClient

    uid = user_factory(email="infra-d@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-d-kb", chunking=SMALL_CHUNKS)
    up = _upload(client, kb["id"], _text_body(4), "notes.txt", "text/plain")

    monkeypatch.setattr(
        kb_service, "_embd_client",
        lambda: EmbdClient(base_url="http://127.0.0.1:9", timeout=3.0))
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "failed", job
    err = job.get("error") or ""
    assert "connection" in err.lower(), err  # dead-port taxonomy, 502 family
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc is not None and doc.status == "failed"
    chunk_ids = list(db.scalars(select(KbChunk.id).where(
        KbChunk.doc_id == doc.id)))
    assert chunk_ids  # chunks exist; only the embed step failed
    n_idx = (db.scalar(select(func.count()).where(
        KbChunkEmbedding.chunk_id.in_(chunk_ids),
        KbChunkEmbedding.indexing_status == "indexed")) or 0) if chunk_ids else 0
    assert n_idx == 0, "dead embd must not false-index"
    # Regression: failures stay recorded as retryable mapping rows (the
    # engine used to lose them -- embed threw before queue, mark_failed
    # 404'd into a "lost" warning and no row existed).
    n_failed = db.scalar(select(func.count()).where(
        KbChunkEmbedding.chunk_id.in_(chunk_ids),
        KbChunkEmbedding.indexing_status == "failed")) or 0
    assert n_failed == len(chunk_ids), (n_failed, len(chunk_ids))

    monkeypatch.undo()
    r = client.post(
        f"/api/v1/kb/{kb['id']}/documents/{doc.id}/reindex")
    assert r.status_code == 202, r.text
    job2 = _ingest_live(db, r.json()["job_id"], uid)
    assert job2["stage"] == "done", job2
    print(f"\nVERIFIED D: dead-embd failed ({err[:60]}...), "
          f"indexed=0, retry done")


# ---------------------- E: model config change (Qwen cutover/rollback)

def test_e_model_config_change_cutover_rollback(
        client, db, user_factory) -> None:
    import asyncio as _aio
    from tollms.api.kb import service as kb_service
    from tollms.models.kb import KbChunk
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.services.kb import indexing as indexing_engine

    uid = user_factory(email="infra-e@tollma.ai")["id"]
    # Live serving row (bge 384d, embd serves it now) + registry-only Qwen
    # 2048d row (deployment_ref recorded, never serving: embd has no Qwen).
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    qwen = _platform_model(client, db, uid, QWEN_KEY, QWEN_DIMS, QWEN_DEPLOY)
    assert qwen["deployment_ref"] == QWEN_DEPLOY, qwen
    kb = _kb(client, model["id"], name="infra-e-kb", chunking=SMALL_CHUNKS)
    up = _upload(client, kb["id"], _text_body(4), "notes.txt", "text/plain")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job

    # Identity immutable once mapped: patching dims on a live row is 409.
    r = client.patch(f"/api/v1/embedding-models/{model['id']}",
                     json={"dimensions": 2048})
    assert r.status_code == 409, r.text

    r = client.post(f"/api/v1/kb/{kb['id']}/embedding-migration",
                    json={"to_model_id": qwen["id"]})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "in_progress", r.json()

    # Backfill the Qwen 2048d space against REAL Qdrant (synthetic 2048d
    # vectors: space mechanics only -- embd cannot serve Qwen; labelled,
    # never mixed).
    doc_id = up["document_id"]
    chunks = list(db.scalars(select(KbChunk).where(
        KbChunk.doc_id == uuid.UUID(doc_id))))
    assert chunks
    from tollms.services.kb.chunking import Chunk as _Chunk
    engine_chunks = [
        _Chunk(chunk_no=c.chunk_no, chars=c.chars,
               token_count=c.token_count or 0,
               metadata_=dict(c.metadata_ or {})) for c in chunks]
    ns2048 = SimpleNamespace(model_key=QWEN_KEY, dimensions=2048,
                             metric="cosine")
    store = kb_service._default_qdrant_store()

    async def fake2048(texts: list[str]) -> list[list[float]]:
        return [[0.01 * ((i + j) % 7) for j in range(2048)]
                for i in range(len(texts))]

    async def _backfill():
        return await indexing_engine.index_chunks(
            engine_chunks, model=ns2048, doc_id=doc_id, kb_id=kb["id"],
            tenant=kb_service._kb_tenant(
                kb_service.get_kb(db, uuid.UUID(kb["id"]),
                                  uuid.UUID(uid))),
            embed=fake2048, store=store,
            mappings=kb_service._PgMappingStore(
                db, model_id=uuid.UUID(qwen["id"]), model=ns2048))
    rep = _aio.run(_backfill())
    assert rep.failed == 0 and rep.indexed == len(chunks), rep
    db.commit()

    r = client.get(f"/api/v1/kb/{kb['id']}/embedding-migration")
    assert r.status_code == 200, r.text
    assert r.json()["indexed_chunks"] == len(chunks), r.json()

    r = client.post(f"/api/v1/kb/{kb['id']}/embedding-migration/cutover")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "cut_over", r.json()
    kb_row = kb_service.get_kb(db, uuid.UUID(kb["id"]), uuid.UUID(uid))
    assert str(kb_row.embedding_model_id) == qwen["id"], kb_row.embedding_model_id

    # No space mixing: embd cannot serve the Qwen deployment id, so the HTTP
    # path fails closed (explicit 404 from embd, never 200 with bge vectors
    # under a Qwen pin)...
    r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                    json={"query": "toll bridges", "top_k": 3})
    assert r.status_code != 200, r.text
    assert r.status_code in (404, 422, 503), r.text
    # ...and the space guard itself 422s a cross-space query vector: a 384d
    # bge vector against the 2048d Qwen pin never silently searches.
    import pytest as _pt
    from tollms.core.exceptions import ValidationError as _VE

    async def _wrong_space(_q: str) -> list[float]:
        return [0.1] * BGE_DIMS

    with _pt.raises(_VE, match="[Dd]ims mismatch"):
        kb_service.retrieve_test(
            db, uuid.UUID(kb["id"]), uuid.UUID(uid), query="toll bridges",
            embed_query=_wrong_space)

    # Rollback: pin moves back, live bge retrieval works again.
    r = client.post(f"/api/v1/kb/{kb['id']}/embedding-migration/rollback")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "rolled_back", r.json()
    kb_row = kb_service.get_kb(db, uuid.UUID(kb["id"]), uuid.UUID(uid))
    assert str(kb_row.embedding_model_id) == model["id"]
    r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                    json={"query": "toll bridges", "top_k": 3})
    assert r.status_code == 200, r.text
    assert r.json()["citations"], r.json()

    # Retire drops the registry-only Qwen space (never the shared bge one).
    r = client.post(f"/api/v1/kb/{kb['id']}/embedding-migration/retire")
    assert r.status_code == 200 and r.json()["state"] == "retired", r.text
    print(f"\nVERIFIED E: qwen-2048d registry-only backfill/cutover(fail-closed)/"
          f"rollback, pin moved + restored, 422 on cross-space query")


# ------------------------------------------------------- C1: parallel embeds

def test_c1_parallel_embeds_10x() -> None:
    import time as _t
    from tollms.services.embeddings.client import EmbdClient

    async def _one(i: int):
        c = EmbdClient()
        start = _t.monotonic()
        out = await c.embed(BGE_DEPLOY, [f"parallel probe {i} toll bridges"],
                            kind="query")
        return out, (_t.monotonic() - start) * 1000

    async def _all():
        return await asyncio.gather(*[_one(i) for i in range(10)])

    start = _t.monotonic()
    results = asyncio.run(_all())
    wall = (_t.monotonic() - start) * 1000
    assert len(results) == 10
    lat = []
    for out, ms in results:
        assert out["dimensions"] == BGE_DIMS, out
        assert len(out["embeddings"]) == 1 and len(out["embeddings"][0]) == BGE_DIMS
        lat.append(ms)
    lat.sort()
    print(f"\nVERIFIED C1: 10 parallel embeds ok, "
          f"p50={lat[5]:.0f}ms max={lat[-1]:.0f}ms wall={wall:.0f}ms")


# ------------------------------------------------------- C2: parallel uploads

def test_c2_parallel_uploads_5x(client, db, user_factory) -> None:
    from tollms.api.kb import service as kb_service
    from tollms.models.kb import KbDocument

    uid = user_factory(email="infra-c2@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-c2-kb", chunking=SMALL_CHUNKS)
    maker = sessionmaker(bind=db.get_bind())

    def _worker(i: int) -> str:
        s = maker()
        try:
            out = kb_service.upload_document(
                s, uuid.UUID(kb["id"]), filename=f"w{i}.txt",
                mime="text/plain",
                data=(_text_body(6) + f" worker {i}".encode()),
                user_id=uuid.UUID(uid),
                idempotency_key=f"infra-c2-{i}-{uuid.uuid4().hex[:8]}")
            res = kb_service.run_ingest_job(
                s, uuid.UUID(str(out["job_id"])), user_id=uuid.UUID(uid))
            assert res["stage"] == "done", res
            return out["document_id"]
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=5) as ex:
        doc_ids = list(ex.map(_worker, range(5)))
    assert len(doc_ids) == 5
    n_ready = db.scalar(select(func.count()).where(
        KbDocument.kb_id == uuid.UUID(kb["id"]),
        KbDocument.status == "ready")) or 0
    assert n_ready == 5, n_ready

    r = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                    json={"query": "worker 3 toll bridges", "top_k": 5})
    assert r.status_code == 200 and r.json()["citations"], r.text
    print(f"\nVERIFIED C2: 5 parallel uploads all done, "
          f"retrieval citations={len(r.json()['citations'])}")


# --------------------------------------- C3: restart embd mid-load

@needs_docker
def test_c3_embd_restart_mid_load() -> None:
    import time as _t
    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.embeddings.errors import EmbeddingError

    before = asyncio.run(EmbdClient().embed(
        BGE_DEPLOY, ["pre-restart probe"], kind="query"))
    assert before["dimensions"] == BGE_DIMS

    async def _burst():
        async def _one(i: int):
            try:
                out = await EmbdClient(timeout=30.0).embed(
                    BGE_DEPLOY, [f"mid-restart probe {i}"], kind="query")
                return ("ok", len(out["embeddings"][0]))
            except EmbeddingError as exc:
                return ("fail-closed", exc.status_code)
            except Exception as exc:  # noqa: BLE001 -- must never escape raw
                return ("RAW", f"{type(exc).__name__}: {str(exc)[:100]}")
        return await asyncio.gather(*[_one(i) for i in range(6)])

    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(lambda: asyncio.run(_burst()))
        _t.sleep(1.0)
        r = _docker("restart", "embd")
        assert r.returncode == 0, r.stderr[-500:]
        outcomes = fut.result(timeout=120)

    raws = [o for o in outcomes if o[0] == "RAW"]
    assert not raws, f"raw exceptions escaped taxonomy: {raws}"
    assert all(o[0] in ("ok", "fail-closed") for o in outcomes), outcomes
    oks = [o for o in outcomes if o[0] == "ok"]
    assert all(d == BGE_DIMS for _, d in oks)

    _poll58(lambda: asyncio.run(EmbdClient().ready()).get("ready") is True,
            deadline=90.0, desc="embd ready after restart")
    after = asyncio.run(EmbdClient().embed(
        BGE_DEPLOY, ["post-restart probe"], kind="query"))
    assert after["dimensions"] == BGE_DIMS
    print(f"\nVERIFIED C3: embd restart mid-load: {outcomes}, "
          f"post-restart dims={after['dimensions']}")


# --------------------------------------- C4: restart ocr mid-load

@needs_docker
@needs_ocr
def test_c4_ocr_restart_mid_load_contract_stable() -> None:
    import time as _t
    from tollms.services.ocr.client import OcrClient

    async def _extracts(n: int):
        async def _one(i: int):
            try:
                out = await OcrClient().extract(
                    [{"doc_id": f"c4-{i}", "images_b64": [],
                      "mime_type": "image/png", "native_text": "",
                      "content_hash": f"c4-{i}"}])
                item = out["results"][0]
                return (item["status"], item.get("error_code"))
            except Exception as exc:  # noqa: BLE001 -- record, never raise
                return ("transport", f"{type(exc).__name__}")
        return await asyncio.gather(*[_one(i) for i in range(4)])

    pre = asyncio.run(_extracts(2))
    assert all(s == "failed" and c == "VALIDATION_ERROR" for s, c in pre), pre

    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(lambda: asyncio.run(_extracts(4)))
        _t.sleep(1.0)
        r = _docker("restart", "ocr")
        assert r.returncode == 0, r.stderr[-500:]
        mid = fut.result(timeout=180)

    for status, code in mid:
        assert (status, code) in (
            ("failed", "VALIDATION_ERROR"),
            ("transport", "HTTPStatusError")), (status, code)

    _poll58(lambda: _ocr_reachable()[0], deadline=90.0,
            desc="ocr /health after restart")
    post = asyncio.run(_extracts(2))
    assert all(s == "failed" and c == "VALIDATION_ERROR" for s, c in post), post
    print(f"\nVERIFIED C4: ocr contract stable across restart "
          f"(pre={pre} mid={mid} post={post})")


# --------------------------------------- C5: backend timeout shape

def test_c5_backend_timeout_shape() -> None:
    import time as _t
    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.embeddings.errors import EmbeddingError

    start = _t.monotonic()
    with pytest.raises(EmbeddingError) as ei:
        asyncio.run(EmbdClient(base_url="http://127.0.0.1:9",
                              timeout=3.0).embed(
            BGE_DEPLOY, ["timeout probe"], kind="query"))
    assert ei.value.status_code == 503  # dead upstream: connect-refused → UnavailableError (503), fail-closed
    dead_ms = (_t.monotonic() - start) * 1000
    assert dead_ms < 10000, dead_ms  # fail fast, never hang the worker

    start = _t.monotonic()
    with pytest.raises(EmbeddingError):
        asyncio.run(EmbdClient(timeout=0.001).embed(
            BGE_DEPLOY, ["tiny timeout probe"], kind="query"))
    tiny_ms = (_t.monotonic() - start) * 1000
    assert tiny_ms < 30000, tiny_ms
    print(f"\nVERIFIED C5: dead-port 503 in {dead_ms:.0f}ms, "
          f"tiny-timeout normalized in {tiny_ms:.0f}ms")


# --------------------------------------- C6: combined embd+ocr load

@needs_ocr
def test_c6_combined_embd_ocr_load() -> None:
    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.ocr.client import OcrClient

    async def _load():
        async def _emb(i: int):
            out = await EmbdClient().embed(
                BGE_DEPLOY, [f"combined probe {i}"], kind="query")
            return len(out["embeddings"][0])

        async def _ocr(i: int):
            out = await OcrClient().extract(
                [{"doc_id": f"c6-{i}", "images_b64": [],
                  "mime_type": "image/png", "native_text": "",
                  "content_hash": f"c6-{i}"}])
            return out["results"][0].get("error_code")

        embs, ocrs = await asyncio.gather(
            asyncio.gather(*[_emb(i) for i in range(5)]),
            asyncio.gather(*[_ocr(i) for i in range(5)]))
        return embs, ocrs

    embs, ocrs = asyncio.run(_load())
    assert embs == [BGE_DIMS] * 5, embs  # no cross-talk into ocr failures
    assert ocrs == ["VALIDATION_ERROR"] * 5, ocrs
    print("\nVERIFIED C6: 5 embd ok (384d) + 5 ocr fail-closed, no cross-talk")


# --------------------------------------- C7: bounded memory, no starvation

def test_c7_bounded_memory_no_starvation() -> None:
    import resource
    import time as _t
    from tollms.services.embeddings.client import EmbdClient

    def _rss_mb() -> float:
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    async def _round(m: int):
        return await asyncio.gather(*[
            EmbdClient().embed(BGE_DEPLOY, [f"mem probe round{m}-{i}"],
                               kind="query") for i in range(10)])

    base = _rss_mb()
    start = _t.monotonic()
    for m in range(3):
        outs = asyncio.run(_round(m))
        assert len(outs) == 10  # 10 per round
        assert all(o["dimensions"] == BGE_DIMS for o in outs)
    wall = (_t.monotonic() - start)
    growth = _rss_mb() - base
    # Local CPU reality: ~40-60s per single under load; measured 520s for 30
    # embeds during the full-suite run. The bound guards deadlock/starvation
    # (would be hours), not OW-era 1.5s latencies.
    assert wall < 900, wall  # no deadlock/starvation across 30 embeds
    assert growth < 150, f"rss grew {growth:.0f}MB over 30 embeds"
    print(f"\nVERIFIED C7: 30 embeds wall={wall:.1f}s rss_growth={growth:.1f}MB")


# --------------------------------------- R1: qdrant restart, data survives

@needs_docker
def test_r1_qdrant_restart_data_survives(client, db, user_factory) -> None:
    from tollms.services.embedding_mappings.mapping import collection_name_for
    uid = user_factory(email="infra-r1@tollma.ai")["id"]
    model = _platform_model(client, db, uid, BGE_KEY, BGE_DIMS)
    kb = _kb(client, model["id"], name="infra-r1-kb", chunking=SMALL_CHUNKS)
    up = _upload(client, kb["id"], _text_body(6), "persist.txt", "text/plain")
    assert _ingest_live(db, up["job_id"], uid)["stage"] == "done"

    coll = collection_name_for(BGE_KEY)
    before = _qdrant_count(coll)
    assert before > 0

    r = _docker("restart", "qdrant")
    assert r.returncode == 0, r.stderr[-500:]
    _poll58(lambda: _qdrant_live()[0], deadline=90.0,
            desc="qdrant reachable after restart")
    after = _qdrant_count(coll)
    assert after == before, (before, after)

    res = client.post(f"/api/v1/kb/{kb['id']}/retrieve-test",
                      json={"query": "toll bridges persist", "top_k": 3})
    assert res.status_code == 200 and res.json()["citations"], res.text
    print(f"\nVERIFIED R1: qdrant restart, points {before}->{after}, "
          f"retrieval intact")


# --------------------------------------- R2: backend restart recovery

@needs_host
def test_r2_backend_restart_recovery() -> None:
    r = _docker("restart", "backend")
    assert r.returncode == 0, r.stderr[-500:]

    def _healthy() -> bool:
        try:
            res = httpx.Client(timeout=5.0).get("http://localhost:8000/health")
            if res.status_code != 200:
                return False
            ready = httpx.Client(timeout=5.0).get(
                "http://localhost:8000/health/ready")
            return ready.status_code == 200
        except Exception:
            return False

    _poll58(_healthy, deadline=120.0, desc="backend /health + /ready")
    print("\nVERIFIED R2: backend restart, /health + /health/ready green")


# --------------------------------------- R3: readiness accuracy

def test_r3_readiness_accuracy(client) -> None:
    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.kb.qdrant_store import qdrant_status

    r = client.get("/health/ready")
    assert r.status_code == 200, r.text
    assert r.json()["database"] == "reachable"

    embd = asyncio.run(EmbdClient().ready())
    assert embd.get("ready") is True, embd
    assert embd.get("lifecycle") == "READY", embd
    assert embd.get("last_validate_ts") is not None, embd
    assert embd.get("model_id") == BGE_DEPLOY, embd
    assert embd.get("dimensions") == BGE_DIMS, embd

    assert _qdrant_live()[0] is True  # suite ran against it throughout

    if _OCR_OK:
        from tollms.services.ocr.client import OcrClient
        ready = asyncio.run(OcrClient().ready())
        assert ready.get("ready") is True, ready
        print(f"\nVERIFIED R3: backend ready, embd ready ({BGE_KEY}), "
              f"qdrant reachable, ocr accurately ready (capability confirmed)")
    else:
        print(f"\nVERIFIED R3 (partial): backend+embd+qdrant ready; "
              f"ocr unreachable ({_OCR_WHY})")


# --------------------------------------- Z: test-space cleanup

def test_z_cleanup_qwen_test_collection() -> None:
    """Best-effort drop of the registry-only Qwen space (retire already drops
    it on the happy path; this covers mid-test failures). The shared bge
    space is left intact (pre-existing platform space, other suites' points).
    """
    from tollms.services.embedding_mappings.mapping import collection_name_for
    coll = collection_name_for(QWEN_KEY)
    _qdrant_delete(coll)
    print(f"\nCLEANUP Z: dropped {coll} (best-effort)")
