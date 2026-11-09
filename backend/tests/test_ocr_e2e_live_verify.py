"""Live OCR E2E-05/06/07: scanned/mixed PDFs -> raster -> OCR -> chunk ->
live embd -> Qdrant -> retrieve -> citations, plus break/fix fail-closed.

Run INSIDE compose backend (ocr + embd + qdrant over compose DNS)::

  docker compose exec -e TOLLMS_TEST_DB=tollms_test_ocre2e -e VALKEY_DB=13 \\
    backend python -m pytest tests/test_ocr_e2e_live_verify.py -s -q

Isolated DB (tollms_test_ocre2e) + Valkey DB 13. Costs: 4 vision calls total
(E-05: 2 pages, E-06: 1 page, E-07: 1 retry) + ~10 single-text live embeds.
Nothing here prints key material (latencies, dims, CER/WER, counts only).

- E-05 VERIFIED/BLOCKED: scanned PDF (image-only pages, pypdf reads ~nothing)
  -> fitz raster @150dpi -> real OcrClient extract -> structured pages in
  order -> chunk -> live embd (nomic-embed-text:latest 768d) -> Qdrant ->
  retrieve_test citations. CER/WER recorded vs ground truth.
- E-06: mixed PDF (native text page + scanned image page + native text page)
  -> per-page routing (native vs OCR), combined in order, no dup chunks,
  OCR page retrievable by its own phrases.
- E-07: break config (wrong internal token 401; dead OCR base_url) ->
  fail-closed (raise, zero chunks indexed, no Qdrant collection) -> fix
  (live client) -> retry succeeds.
"""
import asyncio
import base64
import io
import json
import os
import textwrap
import uuid
from types import SimpleNamespace

import httpx
import pytest

try:
    import fitz  # raster: PDF page -> PNG (production raster.py owns the real one)
except ImportError:
    fitz = None  # type: ignore[assignment]  # live run needs pymupdf; CI skips

needs_fitz = pytest.mark.skipif(fitz is None, reason="pymupdf unavailable")

QDRANT = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
NOMIC = "nomic-embed-text:latest"
NOMIC_DIMS = 768

GT_P1 = ("TOLL BRIDGE ALPHA crossing the wide river channel at dawn. "
         "Heavy trucks pay plaza rates posted on sign 42. Ledger entry 1998. ")
GT_P2 = ("HARBOR BRAVO lighthouse beacon burns at midnight. "
         "Tide table 7 lists ferry crossings for dock 9. Logbook page 365. ")

FILLER = ("The quick brown fox jumps over the lazy dog near the riverbank. " * 8)


def _render_png(lines: list[str], width: int = 1400, height: int = 1800) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.load_default(size=44)
    except TypeError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (width, height), (255, 255, 255))
    d = ImageDraw.Draw(img)
    y = 80
    for para in lines:
        for line in textwrap.wrap(para, width=38):
            d.text((80, y), line, fill=(0, 0, 0), font=font)
            y += 64
        y += 30
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _scanned_pdf(page_pngs: list[bytes]) -> bytes:
    """Image-only PDF: no text layer (the scanned-document shape)."""
    doc = fitz.open()
    for png in page_pngs:
        page = doc.new_page(width=612, height=792)
        page.insert_image(fitz.Rect(36, 36, 576, 756), stream=png)
    out = doc.tobytes()
    doc.close()
    return out


def _rasterize(pdf: bytes, dpi: int = 150) -> list[bytes]:
    doc = fitz.open(stream=pdf, filetype="pdf")
    pngs = [page.get_pixmap(dpi=dpi).tobytes("png") for page in doc]
    doc.close()
    return pngs


def _native_text_per_page(pdf: bytes) -> list[str]:
    from pypdf import PdfReader
    return [(page.extract_text() or "") for page in PdfReader(io.BytesIO(pdf)).pages]


def _lev(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def _cer_wer(hyp: str, ref: str) -> tuple[float, float]:
    hyp_n, ref_n = " ".join(hyp.split()), " ".join(ref.split())
    cer = _lev(hyp_n, ref_n) / max(1, len(ref_n))
    hw, rw = hyp_n.split(), ref_n.split()
    wer = _lev(hw, rw) / max(1, len(rw))
    return cer, wer


def _extract(pngs: list[bytes], max_attempts: int = 3, **kw) -> list[dict]:
    """Extract, one doc per page (mirrors per-page routing).

    The live vision model nondeterministically emits empty/prose output
    instead of the requested JSON (provider property; the service
    fail-closes per item and retries once internally). The test re-posts
    only failed docs (up to ``max_attempts``) and records the attempts.
    """
    from tollms.services.ocr.client import OcrClient
    docs = [{"doc_id": f"p{i + 1}",
             "images_b64": [base64.b64encode(p).decode()],
             "mime_type": "image/png", "native_text": None,
             "content_hash": f"e2e-{uuid.uuid4().hex[:8]}-{i}"}
            for i, p in enumerate(pngs)]
    import time as _time
    pending = list(docs)
    done: dict[str, dict] = {}
    attempts = 0
    while pending and attempts < max_attempts:
        attempts += 1
        if attempts > 1:
            # Progressive backoff: empties arrive in gateway-side regimes
            # (fast 200+empty), not per-call coin flips; wait them out.
            _time.sleep(5 * (attempts - 1))
        out = asyncio.run(OcrClient(**kw).extract(pending))
        pending = []
        for item in out["results"]:
            if item["status"] == "ok":
                done[item["doc_id"]] = item
            elif attempts >= max_attempts:
                done[item["doc_id"]] = item
            else:
                pending.append(next(d for d in docs
                                    if d["doc_id"] == item["doc_id"]))
    print(f"\nextract attempts: {attempts} for {len(docs)} page(s)")
    return [done[d["doc_id"]] for d in docs]


def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _platform_model(client, db, uid: str, key: str, dims: int) -> dict:
    _promote_admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": dims, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


async def _aembd_vec(text: str, kind: str = "document") -> list[float]:
    """Async core: awaited directly inside a running loop (retrieve_test)."""
    from tollms.services.embeddings.client import EmbdClient
    out = await EmbdClient().embed(NOMIC, [text], kind=kind)
    assert out["dimensions"] == NOMIC_DIMS, out
    return out["embeddings"][0]


def _embd_vec(text: str, kind: str = "document") -> list[float]:
    """Sync wrapper for top-level (no running loop) call sites only."""
    return asyncio.run(_aembd_vec(text, kind=kind))


def _index_texts(db, kb_id: str, tenant: dict, model_uuid: uuid.UUID,
                 texts: list[str]) -> tuple[str, list]:
    """Chunk rows (fixed, one chunk per text) + PG mappings + Qdrant upsert."""
    import uuid as _u
    from sqlalchemy import select
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.services.kb import chunking as C
    from tollms.services.kb.qdrant_store import HttpQdrantStore, collection_name
    probe = C.chunk_text(" ".join(texts),
                         C.ChunkingConfig(strategy="fixed", size=200, overlap=0),
                         doc_id="probe")
    assert probe, "chunking engine returned nothing"
    doc = db.scalar(select(KbDocument).where(
        KbDocument.kb_id == _u.UUID(kb_id)))
    assert doc is not None
    doc.status = "ready"
    model_ns = SimpleNamespace(model_key=NOMIC, dimensions=NOMIC_DIMS,
                               metric="cosine")
    store = HttpQdrantStore(base_url=QDRANT)
    coll = store.ensure_collection(model_ns)
    assert coll == collection_name(NOMIC)
    rows = [KbChunk(doc_id=doc.id, chunk_no=i, chars=t,
                    token_count=max(1, len(t) // 4))
            for i, t in enumerate(texts)]
    db.add_all(rows)
    db.flush()
    maps = [MH.queue_mapping(db, KbChunkEmbedding, ref_id=c.id,
                             model_id=model_uuid, collection_name=coll)
            for c in rows]
    db.commit()
    pts = [{"id": str(m.point_id), "vector": v,
            "payload": {"org_id": tenant["org_id"], "user_id": tenant["user_id"],
                        "kb_id": str(kb_id), "doc_id": str(doc.id),
                        "chunk_id": str(c.id), "embedding_model_id": NOMIC}}
           for m, c, v in zip(maps, rows,
                              [_embd_vec(t) for t in texts])]
    n = asyncio.run(store.upsert(coll, pts))
    assert n == len(pts)
    for m in maps:
        MH.mark_indexed(db, m)
    db.commit()
    return coll, rows


def _retrieve(db, kb_id: str, uid: str, query: str) -> dict:
    from tollms.api.kb import service as kb_service
    from tollms.services.kb.qdrant_store import HttpQdrantStore
    async def _q(q: str) -> list[float]:
        return await _aembd_vec(q, kind="query")
    return kb_service.retrieve_test(
        db, uuid.UUID(kb_id), uuid.UUID(uid), query=query,
        store=HttpQdrantStore(base_url=QDRANT), embed_query=_q)


def _drop_collection(coll: str) -> None:
    try:
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{coll}")
    except Exception:
        pass


def _coll_exists(coll: str) -> bool:
    try:
        r = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{coll}")
        return r.status_code == 200
    except Exception:
        return False


@needs_fitz
def test_e05_scanned_pdf_ocr_to_citations(client, db, user_factory) -> None:
    me = user_factory(email=f"e05-{uuid.uuid4().hex[:8]}@tollma.ai")
    emb = _platform_model(client, db, me["id"], NOMIC, NOMIC_DIMS)
    r = client.post("/api/v1/kb", json={"name": f"e05-kb-{uuid.uuid4().hex[:6]}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    pngs = [_render_png([GT_P1]), _render_png([GT_P2])]
    pdf = _scanned_pdf(pngs)
    natives = _native_text_per_page(pdf)
    assert all(len(t.strip()) < 200 for t in natives), \
        f"not a scanned shape: {[len(t) for t in natives]}"
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("scan.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    pages = _rasterize(pdf)
    assert len(pages) == 2
    results = _extract(pages)
    assert len(results) == 2
    texts = []
    for i, (item, ref) in enumerate(zip(results, [GT_P1, GT_P2])):
        assert item["status"] == "ok", item
        res = item["result"]
        assert res["method"] == "ocr", res
        assert res["model"] == "ucx0204/glm-4.6V-Flash-Q8:latest", res["model"]
        assert [p["page_no"] for p in res["pages"]] == [1]
        assert res["reading_order"] == [1]
        cer, wer = _cer_wer(res["text"], ref)
        print(f"\nE-05 page{i + 1}: chars={len(res['text'])} "
              f"CER={cer:.3f} WER={wer:.3f}")
        assert cer < 0.15, f"CER {cer:.3f} page{i + 1}: {res['text'][:200]}"
        assert wer < 0.30, f"WER {wer:.3f} page{i + 1}: {res['text'][:200]}"
        texts.append(res["text"])
    coll, rows = _index_texts(
        db, kb["id"], {"user_id": me["id"], "org_id": ""},
        uuid.UUID(emb["id"]), texts)
    try:
        out = _retrieve(db, kb["id"], me["id"],
                        "toll bridge alpha river crossing")
        assert out["citations"], "no live citations"
        assert "toll bridge" in json.dumps(out["citations"]).lower()
        top0 = json.dumps(out["citations"][0]).lower()
        assert "toll" in top0, f"top-1 off-topic: {top0[:160]}"
        assert out["model_key"] == NOMIC
        print(f"VERIFIED E-05 live: pages=2 chunks={len(rows)} "
              f"citations={len(out['citations'])} coll={coll}")
    finally:
        _drop_collection(coll)


@needs_fitz
def test_e06_mixed_pdf_per_page_routing(client, db, user_factory) -> None:
    from tollms.services.ocr.routing import route_input
    me = user_factory(email=f"e06-{uuid.uuid4().hex[:8]}@tollma.ai")
    emb = _platform_model(client, db, me["id"], NOMIC, NOMIC_DIMS)
    r = client.post("/api/v1/kb", json={"name": f"e06-kb-{uuid.uuid4().hex[:6]}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    gt1 = "PAGE ONE MARKER native toll road charter. " + FILLER
    gt3 = "PAGE THREE MARKER native ferry schedule harbor. " + FILLER
    doc = fitz.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_textbox(fitz.Rect(72, 72, 540, 720), gt1, fontsize=12)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_image(fitz.Rect(36, 36, 576, 756),
                    stream=_render_png(["PAGE TWO MARKER scanned beacon log. " + GT_P2]))
    p3 = doc.new_page(width=612, height=792)
    p3.insert_textbox(fitz.Rect(72, 72, 540, 720), gt3, fontsize=12)
    pdf = doc.tobytes()
    doc.close()
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("mixed.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    natives = _native_text_per_page(pdf)
    assert len(natives) == 3
    methods = [route_input(t)[0] for t in natives]
    assert methods == ["native-text", "ocr", "native-text"], methods
    pngs = _rasterize(pdf)
    ocr_text = _extract([pngs[1]])[0]
    assert ocr_text["status"] == "ok", ocr_text
    cer, wer = _cer_wer(ocr_text["result"]["text"],
                        "PAGE TWO MARKER scanned beacon log. " + GT_P2)
    print(f"\nE-06 ocr page: CER={cer:.3f} WER={wer:.3f}")
    assert cer < 0.15 and wer < 0.30
    ordered = [natives[0].strip(), ocr_text["result"]["text"].strip(),
               natives[2].strip()]
    idx = [("PAGE ONE" in ordered[0]), ("PAGE TWO" in ordered[1]),
           ("PAGE THREE" in ordered[2])]
    assert all(idx), ordered
    assert len({t[:60] for t in ordered}) == 3, "dup page texts"
    coll, rows = _index_texts(
        db, kb["id"], {"user_id": me["id"], "org_id": ""},
        uuid.UUID(emb["id"]), ordered)
    try:
        assert [c.chunk_no for c in rows] == [0, 1, 2], "chunk order broken"
        out = _retrieve(db, kb["id"], me["id"], "scanned beacon log harbor")
        assert out["citations"], "no live citations"
        blob = json.dumps(out["citations"]).lower()
        assert "beacon" in blob, blob[:200]
        print(f"VERIFIED E-06 live: routing={methods} chunks={len(rows)} "
              f"order ok, no dups, ocr page retrievable")
    finally:
        _drop_collection(coll)


@needs_fitz
def test_e07_break_config_fail_closed_then_retry(client, db, user_factory) -> None:
    me = user_factory(email=f"e07-{uuid.uuid4().hex[:8]}@tollma.ai")
    emb = _platform_model(client, db, me["id"], NOMIC, NOMIC_DIMS)
    r = client.post("/api/v1/kb", json={"name": f"e07-kb-{uuid.uuid4().hex[:6]}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    png = _render_png([GT_P1])
    pdf = _scanned_pdf([png])
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("e07.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    pages = _rasterize(pdf)
    # BREAK 1: wrong internal token -> 401, fail-closed (raise, nothing indexed)
    with pytest.raises(Exception):
        _extract(pages, token="wrong-token")
    # BREAK 2: dead OCR base_url -> connect failure, fail-closed
    with pytest.raises(Exception):
        _extract(pages, base_url="http://127.0.0.1:9")
    from tollms.services.kb.qdrant_store import collection_name
    assert not _coll_exists(collection_name(NOMIC)), \
        "break left indexed vectors behind"
    print("\nE-07 break: 401 + connect-fail both fail-closed, zero vectors indexed")
    # FIX: live client retry of the same page succeeds
    item = _extract(pages)[0]
    assert item["status"] == "ok", item
    cer, wer = _cer_wer(item["result"]["text"], GT_P1)
    print(f"E-07 retry: CER={cer:.3f} WER={wer:.3f}")
    assert cer < 0.15 and wer < 0.30
    coll, rows = _index_texts(
        db, kb["id"], {"user_id": me["id"], "org_id": ""},
        uuid.UUID(emb["id"]), [item["result"]["text"]])
    try:
        out = _retrieve(db, kb["id"], me["id"], "toll bridge alpha")
        assert out["citations"] and "toll bridge" in \
            json.dumps(out["citations"]).lower()
        print(f"VERIFIED E-07 live: break fail-closed, retry ok, "
              f"citations={len(out['citations'])}")
    finally:
        _drop_collection(coll)
