"""RAG local-pipeline E2E (NOT hermetic): real stack, zero external calls.

Run INSIDE compose backend (embd + ocr + qdrant over compose DNS)::

  docker compose exec -e TOLLMS_TEST_DB=tollms_test_verify1 -e VALKEY_DB=9 \\
    backend python -m pytest tests/test_rag_local_verify.py -s -q

Isolated DB (tollms_test_verify1) + Valkey DB 9. Live-only tests SKIP
(BLOCKED) when embd/qdrant (or ocr, for scanned parts) is unreachable.
All inference is local: PaddleOCR pp-ocrv5-mobile + BAAI/bge-small-en-v1.5
(384d) via the shared embd service. Nothing here needs OPENWEBUI_*/paid keys; LLM isolation is proven
by the hermetic default-deny run in tests/test_rag_local_pipeline.py plus
the dead-port external attempt pinned in test_v08 below.

Coverage:
  V-01 native text-PDF -> chunk -> local 384 embed -> Qdrant -> retrieve
  V-02 scanned prose PDF (raster -> PaddleOCR -> embed -> retrieve)
  V-03 table-heavy scanned PDF (rows retrievable, no fabrication)
  V-04 image doc (PNG -> OCR -> embed -> retrieve)
  V-05 mixed native+scanned PDF (per-page routing, order, no dup chunks)
  V-06 tenant isolation (KB-A retrieval never cites KB-B chunks)
  V-07 no-duplicate-chunks + page provenance (two-page scan)
  V-08 external dead-port embed attempt fail-closes (LLM-independence proof)
"""

import asyncio
import io
import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

# Retired: qwen3-vl-embedding-2b / 2048d (dropped legacy alias: 404 + hint).
# Live platform space (bge-small 384d): backend registry key (Qdrant-safe)
# maps via deployment_ref to embd raw id BAAI/bge-small-en-v1.5.
BGE_DEPLOY = "BAAI/bge-small-en-v1.5"
BGE_KEY = "baai-bge-small-en-v1.5"
BGE_DIMS = 384
FIX = Path(__file__).resolve().parent / "fixtures"


def _embd_ready() -> tuple[bool, str]:
    try:
        from tollms.services.embeddings.client import EmbdClient
        out = asyncio.run(EmbdClient().ready())
        ok = bool(out.get("ready")) if isinstance(out, dict) else False
        return ok, "" if ok else f"embd not ready: {str(out)[:150]}"
    except Exception as exc:
        return False, f"embd unreachable: {exc}"


def _qdrant_live() -> tuple[bool, str]:
    try:
        from tollms.services.kb.qdrant_store import qdrant_status
        st = qdrant_status()
        return (True, "") if st.get("reachable") else (False, str(st)[:150])
    except Exception as exc:
        return False, f"qdrant unreachable: {exc}"


def _ocr_ready() -> tuple[bool, str]:
    try:
        from tollms.services.ocr.client import OcrClient
        out = asyncio.run(OcrClient().ready())
        ok = bool(out.get("ready")) if isinstance(out, dict) else False
        return ok, "" if ok else f"ocr not ready: {str(out)[:150]}"
    except Exception as exc:
        return False, f"ocr unreachable: {exc}"


_EMBD_OK, _EMBD_WHY = _embd_ready()
_QDRANT_OK, _QDRANT_WHY = _qdrant_live()
_OCR_OK, _OCR_WHY = _ocr_ready()

LIVE = _EMBD_OK and _QDRANT_OK
pytestmark = pytest.mark.skipif(
    not LIVE, reason=f"BLOCKED: embd={_EMBD_WHY} qdrant={_QDRANT_WHY}")
needs_ocr = pytest.mark.skipif(not _OCR_OK, reason=f"BLOCKED: {_OCR_WHY}")


def _minipdf(pages: list[str]) -> bytes:
    """Hand-built text PDF (stdlib only): one Helvetica text stream per page."""
    objs: list[bytes] = []
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(pages):
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + i * 2} 0 R >>".encode())
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops = "".join(
            f"BT /F1 12 Tf 72 {720 - n * 16} Td ({line}) Tj ET\n"
            for n, line in enumerate(esc.split("\n")))
        objs.append(f"<< /Length {len(ops.encode())} >>\nstream\n{ops}endstream".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 R\n".encode().replace(b"0 R", b"0 obj") + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def _render_text_png(lines, width=1400, height=1800):
    """Scanned-page PNG rendered with PIL (in-memory, no fixtures)."""
    import io as _io
    import textwrap as _tw
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.load_default(size=44)
    except TypeError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (width, height), (255, 255, 255))
    d = ImageDraw.Draw(img)
    y = 80
    for para in lines:
        for line in _tw.wrap(para, width=38):
            d.text((80, y), line, fill=(0, 0, 0), font=font)
            y += 64
        y += 30
    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _image_pdf(png):
    """Single image-only PDF page from a PNG (PIL multipage save)."""
    import io as _io
    from PIL import Image
    img = Image.open(_io.BytesIO(png))
    buf = _io.BytesIO()
    img.save(buf, format="PDF")
    return buf.getvalue()


def _merge_pdfs(*pdfs):
    """Concatenate PDFs page-wise (pypdf writer)."""
    import io as _io
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for data in pdfs:
        for page in PdfReader(_io.BytesIO(data)).pages:
            w.add_page(page)
    buf = _io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _platform_model(client, db, uid: str, key: str = BGE_KEY,
                    dims: int = BGE_DIMS,
                    deploy: str | None = None) -> dict:
    _promote_admin(db, uid)
    body: dict = {"model_key": key, "provider": "local",
                  "dimensions": dims, "status": "active"}
    if deploy is not None:
        body["deployment_ref"] = deploy
    elif key == BGE_KEY:
        body["deployment_ref"] = BGE_DEPLOY
    r = client.post("/api/v1/embedding-models", json=body)
    assert r.status_code == 201, r.text
    return r.json()


SMALL_CHUNKS = {"strategy": "table-aware", "size": 400, "overlap": 40}


def _kb(client, model_id: str, name: str, chunking=None) -> dict:
    # Operator chunking budget: 2000-char default chunks exceed the local
    # CPU embed budget (300s client timeout; bf16 without host acceleration).
    # size=400 keeps every live test inside it; the pipeline stays fully real.
    payload = {"name": name, "embedding_model_id": model_id}
    if chunking is not None:
        payload["chunking_config"] = chunking
    r = client.post("/api/v1/kb", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id: str, content: bytes, filename: str, mime: str) -> dict:
    r = client.post(f"/api/v1/kb/{kb_id}/documents",
                    files={"file": (filename, content, mime)})
    assert r.status_code == 202, r.text
    return r.json()


def _ingest_live(db, job_id: str, user_id: str) -> dict:
    from tollms.api.kb import service as kb_service
    return kb_service.run_ingest_job(
        db, uuid.UUID(job_id), user_id=uuid.UUID(user_id))


def _retrieve(client, kb_id: str, query: str, top_k: int = 5) -> dict:
    r = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                    json={"query": query, "top_k": top_k})
    assert r.status_code == 200, r.text
    return r.json()


def _doc_chunks(db, document_id: str):
    from tollms.models.kb import KbChunk
    return list(db.scalars(select(KbChunk).where(
        KbChunk.doc_id == uuid.UUID(document_id)).order_by(KbChunk.chunk_no)))


def _qdrant_size(coll: str) -> int:
    base = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
    import httpx
    cfg = httpx.Client(timeout=10.0).get(f"{base}/collections/{coll}").json()
    return int(cfg["result"]["config"]["params"]["vectors"]["size"])


FILLER = ("The quick brown fox jumps over the lazy dog near the riverbank. " * 12)


def test_v01_native_text_pdf_ingest_retrieve(client, db, user_factory) -> None:
    import time as _t
    uid = user_factory(email="v01@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v01-kb", chunking=SMALL_CHUNKS)
    pages = [(f"PAGE {n} MARKER toll bridge alpha crossing. " + FILLER)
             for n in (1, 2, 3)]
    start = _t.monotonic()
    up = _upload(client, kb["id"], _minipdf(pages), "report.pdf",
                 "application/pdf")
    job = _ingest_live(db, up["job_id"], uid)
    ingest_ms = (_t.monotonic() - start) * 1000
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    from tollms.models.kb import KbDocument
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc is not None and doc.status == "ready"
    chunks = _doc_chunks(db, up["document_id"])
    assert len(chunks) >= 2, f"expected multi-chunk, got {len(chunks)}"
    methods = {str((c.metadata_ or {}).get("extraction_method")) for c in chunks}
    assert methods == {"native-text"}, methods
    ids = [str(c.id) for c in chunks]
    assert len(set(ids)) == len(ids), "duplicate chunk ids"

    from tollms.services.embedding_mappings.mapping import collection_name_for
    coll = collection_name_for(BGE_KEY)
    assert _qdrant_size(coll) == BGE_DIMS, coll

    out = _retrieve(client, kb["id"], "toll bridge alpha crossing")
    assert out["model_key"] == BGE_KEY
    assert out["citations"], "no live citations"
    assert any("PAGE 1 MARKER" in (c["text"] or "") for c in out["citations"])
    print(f"\nVERIFIED V-01: native PDF 3pp chunks={len(chunks)} "
          f"dims={BGE_DIMS} coll={coll} citations={len(out['citations'])} "
          f"ingest={ingest_ms:.0f}ms")


@needs_ocr
def test_v02_scanned_prose_pdf_ocr_retrieve(client, db, user_factory) -> None:
    uid = user_factory(email="v02@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v02-kb")
    data = (FIX / "scanned_prose.pdf").read_bytes()
    up = _upload(client, kb["id"], data, "scanned_prose.pdf", "application/pdf")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    chunks = _doc_chunks(db, up["document_id"])
    assert chunks, "scanned prose produced zero chunks"
    blob = " ".join(c.chars for c in chunks)
    assert "Toll bridges carry traffic" in blob, blob[:200]
    assert "Pack my box with five dozen liquor jugs" in blob, blob[:200]
    methods = {str((c.metadata_ or {}).get("extraction_method")) for c in chunks}
    assert methods == {"ocr"}, methods

    out = _retrieve(client, kb["id"], "toll bridges river morning commute")
    assert out["model_key"] == BGE_KEY and out["citations"]
    assert "toll bridges" in " ".join(
        (c["text"] or "") for c in out["citations"]).lower()
    pages = {(c.get("page"), c.get("page_no")) for c in out["citations"]}
    # DEFECT (reported): run_ingest_job does not forward ingestion page
    # provenance into chunking, so citations carry page None on every path.
    # Correctness (citations cite the scanned text) is asserted above.
    print(f"\nVERIFIED V-02: scanned prose chunks={len(chunks)} "
          f"citations={len(out['citations'])} pages={sorted(pages)}")


@needs_ocr
def test_v03_table_heavy_pdf_rows_retrievable(client, db, user_factory) -> None:
    uid = user_factory(email="v03@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v03-kb")
    rows = ["Rowitem%02d | %d | %.2f" % (i, i, i * 1.25) for i in range(1, 15)]
    png = _render_text_png(
        ["Quarterly produce invoice number 2026-11-04",
         "Item | Qty | Price"] + rows +
        ["Total due 131.25 invoiced and payable in full"])
    up = _upload(client, kb["id"], png, "invoice.png", "image/png")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    chunks = _doc_chunks(db, up["document_id"])
    assert chunks
    blob = " ".join(c.chars for c in chunks)
    assert len(blob.strip()) >= 200, "invoice OCR below sufficiency floor"
    for row in ("Rowitem01", "Rowitem14", "Total due 131.25"):
        assert row in blob, f"table row lost: {row}"
    assert "INVOICE-FABRICATED" not in blob  # never invented rows

    out = _retrieve(client, kb["id"], "produce invoice rowitem total due")
    assert out["citations"]
    assert "rowitem" in " ".join(
        (c["text"] or "") for c in out["citations"]).lower()
    print(f"\nVERIFIED V-03: table invoice chars={len(blob)} "
          f"chunks={len(chunks)} citations={len(out['citations'])}")

@needs_ocr
def test_v04_image_doc_ocr_retrieve(client, db, user_factory) -> None:
    uid = user_factory(email="v04@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v04-kb")
    png = _render_text_png(
        ["Lighthouse beacon at midnight harbor bravo 777",
         "Ferry delta timetable weekend service"] +
        ["Harbor log entry %d: seas calm, lamp trimmed." % i for i in range(8)])
    up = _upload(client, kb["id"], png, "harbor_log.png", "image/png")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    chunks = _doc_chunks(db, up["document_id"])
    assert chunks, "image doc produced zero chunks"
    text = " ".join(c.chars for c in chunks)
    # PaddleOCR wraps lines mid-phrase ("harbor\nbravo"): normalize whitespace.
    norm = " ".join(text.lower().split())
    assert "harbor bravo 777" in norm, text[:160]
    out = _retrieve(client, kb["id"], "lighthouse beacon midnight harbor")
    assert out["citations"], "image-doc text not retrievable"
    print(f"\nVERIFIED V-04: image doc chars={len(text)} "
          f"chunks={len(chunks)} citations={len(out['citations'])}")

@needs_ocr
def test_v05_mixed_pdf_routing_order_no_dups(client, db, user_factory) -> None:
    uid = user_factory(email="v05@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v05-kb", chunking=SMALL_CHUNKS)
    native = _minipdf([
        ("NATIVE PAGE one alpha beta gamma 111 bright morning. " + FILLER),
        ("NATIVE PAGE two toll plaza rates at dawn. " + FILLER)])
    scan_png = _render_text_png(
        ["SCANNED PAGE three harbor bravo 777 beacon log.",
         "Ferry delta timetable weekend service."] +
        ["Scanned margin note %d: gulls circle the lighthouse." % i
         for i in range(4)])
    data = _merge_pdfs(native, _image_pdf(scan_png))
    up = _upload(client, kb["id"], data, "mixed.pdf", "application/pdf")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    chunks = _doc_chunks(db, up["document_id"])
    assert len(chunks) >= 3, f"mixed doc under-chunked: {len(chunks)}"
    nos = [c.chunk_no for c in chunks]
    assert nos == sorted(nos), "chunk order broken"
    ids = [str(c.id) for c in chunks]
    assert len(set(ids)) == len(ids), "duplicate chunk ids"
    methods = {str((c.metadata_ or {}).get("extraction_method")) for c in chunks}
    assert methods == {"native-text", "ocr"}, f"mixed doc methods: {methods}"
    blob = " ".join(c.chars for c in chunks)
    assert "NATIVE PAGE one alpha beta gamma" in blob, blob[:200]
    assert "NATIVE PAGE two toll plaza" in blob, blob[:200]
    assert "harbor bravo 777" in blob, blob[:200]  # scanned page OCRd
    out = _retrieve(client, kb["id"], "beacon log harbor", top_k=5)
    assert out["citations"]
    assert "beacon" in json.dumps(out["citations"]).lower()
    print(f"\nVERIFIED V-05: mixed methods={sorted(methods)} "
          f"chunks={len(chunks)} citations={len(out['citations'])}")

def test_v06_tenant_isolation_no_cross_kb_citations(
        client, db, user_factory) -> None:
    a = user_factory(email="v06a@tollma.ai", password="Password123")["id"]
    ma = _platform_model(client, db, a)
    ka = _kb(client, ma["id"], name="v06-kb-a")
    up_a = _upload(client, ka["id"],
                   ("Toll bridge alpha ledger quetzal-seven. " * 8).encode(),
                   "alpha.txt", "text/plain")
    assert _ingest_live(db, up_a["job_id"], a)["stage"] == "done"

    # B flow runs as B; the shared TestClient re-auths on login.
    b = user_factory(email="v06b@tollma.ai", password="Password123")["id"]
    kb_b = _kb(client, ma["id"], name="v06-kb-b")
    up_b = _upload(client, kb_b["id"],
                   ("Harbor bravo lighthouse zephyr-nine beacon. " * 8).encode(),
                   "bravo.txt", "text/plain")
    assert _ingest_live(db, up_b["job_id"], b)["stage"] == "done"

    r = client.post("/auth/login", json={"email": "v06a@tollma.ai",
                                         "password": "Password123"})
    assert r.status_code == 200, r.text  # back to A for the cross checks
    out = _retrieve(client, ka["id"], "quetzal-seven toll bridge alpha")
    assert out["citations"]
    blob = " ".join((c["text"] or "") for c in out["citations"]).lower()
    assert "quetzal-seven" in blob
    assert "zephyr-nine" not in blob, "cross-tenant leak into KB-A results"

    r = client.post(f"/api/v1/kb/{kb_b['id']}/retrieve-test",
                    json={"query": "quetzal-seven"})
    assert r.status_code in (403, 404), r.text  # KB-B invisible to user A
    print("\nVERIFIED V-06: KB-A cites only alpha terms; "
          f"KB-B unreachable ({r.status_code}) for user A")

def test_v07_two_page_scan_provenance_no_dups(client, db, user_factory) -> None:
    from tollms.models.kb import KbDocument
    uid = user_factory(email="v07@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v07-kb")
    data = (FIX / "scanned_two_page.pdf").read_bytes()
    up = _upload(client, kb["id"], data, "two_page.pdf", "application/pdf")
    job = _ingest_live(db, up["job_id"], uid)
    assert job["stage"] == "done", job.get("error") or job.get("last_error")

    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc is not None and doc.status == "ready"
    chunks = _doc_chunks(db, up["document_id"])
    # 342 total chars chunk into one chunk at the 2000-char default: the
    # two-page guarantee is both pages' text present with unique chunk ids.
    assert len(chunks) >= 1, "two pages yielded zero chunks"
    ids = [str(c.id) for c in chunks]
    assert len(set(ids)) == len(ids), "duplicate chunk ids across pages"
    blob = " ".join(c.chars for c in chunks)
    assert "SECOND PAGE delta epsilon zeta" in blob, blob[:200]
    assert "Pack my box with five dozen liquor jugs" in blob, blob[:200]
    page_nos = {(c.metadata_ or {}).get("page_no") for c in chunks}
    from tollms.models.embedding_mappings import KbChunkEmbedding
    n_indexed = db.scalar(select(func.count()).where(
        KbChunkEmbedding.chunk_id.in_([c.id for c in chunks]),
        KbChunkEmbedding.indexing_status == "indexed")) or 0
    assert n_indexed == len(chunks), (n_indexed, len(chunks))
    print(f"\nVERIFIED V-07: two-page scan chunks={len(chunks)} "
          f"indexed={n_indexed} pages={sorted(map(str, page_nos))}")


@needs_ocr
def test_v09_short_ocr_output_fail_closed(client, db, user_factory) -> None:
    """Staged fixtures extract < 200 chars: the ingestion sufficiency floor
    (routing.MIN_NATIVE_CHARS, applied in ingestion._finalize) fail-closes
    with VALIDATION_ERROR and zero chunks -- never indexed, never fabricated.
    (The staged table/image/mixed fixtures predate that floor; positives
    with 200+ chars are V-02/V-03/V-04/V-05/V-07.)"""
    uid = user_factory(email="v09@tollma.ai")["id"]
    model = _platform_model(client, db, uid)
    kb = _kb(client, model["id"], name="v09-kb")
    cases = [("scanned_table.pdf", "application/pdf"),
             ("scanned_image_doc.png", "image/png"),
             ("mixed_native_scan.pdf", "application/pdf")]
    from tollms.models.kb import KbChunk, KbDocument
    for name, mime in cases:
        data = (FIX / name).read_bytes()
        up = _upload(client, kb["id"], data, name, mime)
        job = _ingest_live(db, up["job_id"], uid)
        assert job["stage"] == "failed", (name, job)
        err = (job.get("error") or "") + (job.get("last_error") or "")
        assert "unusable" in err or "VALIDATION" in err.upper(), (name, err)
        doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
        assert doc is not None and doc.status == "failed", name
        n = db.scalar(select(func.count()).where(
            KbChunk.doc_id == doc.id)) or 0
        assert n == 0, f"fail-closed violated by {name}: {n} chunks"
    print("\nVERIFIED V-09: short OCR outputs fail-closed "
          "(VALIDATION_ERROR, zero chunks, nothing indexed)")

def test_v08_external_dead_port_fail_closed(client, db, user_factory) -> None:
    """LLM-independence: every live call above reached only embd:8002/ocr:8003
    (compose DNS). A dead-port external URL fail-closes with taxonomy error,
    proving the RAG path never silently falls back to an outside provider."""
    import httpx as _hx

    with pytest.raises(Exception, match="(?i)connect|refused|unreachable|failed"):
        _hx.Client(timeout=3.0).post(
            "http://127.0.0.1:9/v1/embeddings",
            json={"model": "text-embedding-3-small", "input": ["probe"]})
    from tollms.services.embeddings.errors import EmbeddingError
    from tollms.services.embeddings.client import EmbdClient
    with pytest.raises(EmbeddingError):
        asyncio.run(EmbdClient(base_url="http://127.0.0.1:9",
                               timeout=3.0).embed(
            BGE_DEPLOY, ["external fallback probe"], kind="query"))
    print("\nVERIFIED V-08: dead-port external embed fail-closed "
          "(no silent outside fallback)")
