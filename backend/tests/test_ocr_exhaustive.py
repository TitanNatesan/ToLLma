"""Exhaustive OCR verification (infra campaign Phases 1-2, 4-6-ocr).

Live-gated: tests marked ``needs_live`` run ONLY with
``TOLLMS_LIVE_OCR=1`` plus ``OPENWEBUI_BASE_URL`` / ``OPENWEBUI_API_KEY`` in
the process env (keys via env, never printed, never committed). The live
wiring (OpenWebUI vision endpoint + model) exists IN-TEST ONLY —
``_live_conf`` builds it from env at runtime; nothing endpoint/key-like is
committed here. Default suite runs the hermetic phases (no network).

Config audit result (2026-11-09, live compose env):
  OCR_BASE_URL unset, OCR_MODEL unset, OCR_API_KEY empty,
  OCR_CAPABILITY_CONFIRMED unset -> service defaults to
  base_url=http://localhost:8003 (self), model=qwen-vl-ocr (UNVERIFIED),
  supports_ocr_extraction=None (fail-closed), /ready 503. Exact missing
  config for real inference: OCR_BASE_URL + OCR_MODEL (+ credential if the
  deployment needs one) + OCR_CAPABILITY_CONFIRMED=true after verifying the
  deployment's /v1/models lists the model with OCR/vision support.
Viability probe: OpenWebUI /v1/chat/completions + ucx0204/glm-4.6V-Flash-Q8
transcribes a generated fixture image 8/8 phrases -> VIABLE, battery below
runs the REAL ocr code path (OcrClient -> router -> engine -> adapter).

Per-test record (final 2026-11-09; ~38 vision calls total, all tiny fixtures).
Hermetic: 38 passed. Live: L201/L202/L203/L205 PASS, L204 FAIL (provider 401).
| ID   | Service  | Category | Scenario                        | Type    | Status / evidence |
| T101 | ocr      | config   | defaults fail closed            | herm    | PASS |
| L201 | ocr      | positive | PNG text page, real inference   | live    | PASS (cer 0.109, phrase exact) |
| L202 | ocr      | positive | JPEG text page, real inference  | live    | PASS (cer 0.000-0.391 across runs, phrase exact) |
| L203 | ocr      | positive | multi-page text+table           | live    | PASS (order [1,2], Ada/100 cells exact; 2 calls) |
| L204 | backend  | positive | end-to-end image ingest via OCR | live    | FAIL: gateway transient 401 x2 (chain proven — 401 came FROM vision gateway; fail-closed, no fabrication) |
| L205 | backend  | routing  | native PDF never calls OCR      | live*   | PASS (*0 vision calls, exploding fake untouched) |
| L206 | backend  | routing  | scanned PDF explicit failure    | herm    | PASS (MODEL_UNAVAILABLE, text empty) |
| R301 | backend  | routing  | A: native sufficient, no call   | herm    | PASS |
| R302 | backend  | routing  | B: scanned image invokes OCR   | herm    | PASS (exactly 1 call) |
| R303 | ocr      | routing  | C: mixed sufficient+images      | herm    | PASS (0 extractor calls) |
| R304 | ocr      | routing  | D: OCR failure explicit+retry   | herm    | PASS (no cache-poison, 2 calls) |
| N401-N415 | backend | negative | empty/zero/wrong/mismatch/unsupported/encrypted/truncated/bad-enc/over/at/empty-pages/shapes/malformed/big-dim/traversal/polyglot | herm | PASS (15/15) |
| F501-F512 | ocr  | failure  | down/creds/timeout/malformed/missing-pages/partial/restart/ready + retry regressions | herm | PASS (12/12) |
| S601-S605 | ocr/backend | security | auth matrix/traversal/tmp-dir/isolation/secrecy | herm | PASS (5/5) |
Defect fixed: adapter single-retry on transient 401/408/429/5xx/network +
  unparseable model output (ocr/src/ocr/engine/adapters.py); regressions
  F509-F512. Live evidence: gateway transient-401 rate ~20%, GLM-Flash JSON
  compliance nondeterministic, transcription CER 0.000-0.413 same input."""

from __future__ import annotations

import asyncio
import io
import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

# ocr service code lives in ../ocr/src (repo layout); backend CI containers
# lack it, so ocr-level tests skip there while backend-level tests still run.
_REPO = Path(__file__).resolve().parents[2]
_OCR_SRC = _REPO / "ocr" / "src"
if str(_OCR_SRC) not in sys.path and _OCR_SRC.exists():
    sys.path.insert(0, str(_OCR_SRC))
try:
    from ocr.api.app import create_ocr_app
    from ocr.engine.adapters import QwenVLOCRExtractor
    from ocr.engine.service import ExtractInput, ExtractionService
    OCR_PKG = True
except Exception:
    OCR_PKG = False

import httpx  # noqa: E402

from tollms.core.config import get_settings  # noqa: E402
from tollms.core.exceptions import ValidationError  # noqa: E402
from tollms.services.gateway import attachments as ATT  # noqa: E402
from tollms.services.kb import ingestion as ING  # noqa: E402
from tollms.services.ocr.client import OcrClient  # noqa: E402

VISION_MODEL = "ucx0204/glm-4.6V-Flash-Q8:latest"

LIVE_ENV = os.environ.get("TOLLMS_LIVE_OCR") == "1"
_LIVE_READY = LIVE_ENV and OCR_PKG and bool(
    os.environ.get("OPENWEBUI_BASE_URL") and os.environ.get("OPENWEBUI_API_KEY"))
needs_live = pytest.mark.skipif(
    not _LIVE_READY,
    reason="live OCR battery (needs TOLLMS_LIVE_OCR=1 + OPENWEBUI_* env + ocr pkg)")
needs_ocr = pytest.mark.skipif(not OCR_PKG, reason="needs ocr service package")


# --- ground-truth fixtures (stdlib + PIL/pypdf/fpdf2) ---

PAGE1_LINES = [
    "TOLLMA OCR 123",
    "Pack my box with five dozen liquor jugs.",
    "The quick brown fox jumps over 13 lazy dogs.",
    "Sphinx of black quartz, judge my vow!",
]
TABLE_ROWS = [["Name", "Score"], ["Ada", "97"], ["Grace", "100"]]


def _png(lines: list[str], fmt: str = "PNG") -> bytes:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (700, 60 + 40 * len(lines)), "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((20, 20 + 40 * i), line, fill="black")
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _table_png() -> bytes:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (700, 320), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 15), "Scores table", fill="black")
    y = 60
    for row in TABLE_ROWS:
        d.text((30, y), " | ".join(row), fill="black")
        y += 45
    d.rectangle([20, 50, 680, y], outline="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _native_pdf(paras: int = 12) -> tuple[bytes, str]:
    from fpdf import FPDF
    body = ("Project ToLLma extracts document text for retrieval. " * 8).strip()
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for _ in range(paras):
        pdf.write(8, body + "\n\n")
    return bytes(pdf.output()), body


def _blank_pdf() -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _encrypted_pdf() -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _shapes_pdf() -> bytes:
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_draw_color(0, 0, 0)
    pdf.line(10, 10, 200, 10)
    pdf.rect(10, 20, 100, 50)
    return bytes(pdf.output())


# --- CER / WER (ponytail: O(n*m) DP; strings here are tiny) ---

def _lev(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for x in a:
        cur = [prev[0] + 1]
        for j, y in enumerate(b):
            cur.append(min(prev[j + 1] + 1, cur[j] + 1, prev[j] + (x != y)))
        prev = cur
    return prev[-1]


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def cer(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    return 0.0 if a == b else _lev(list(a), list(b)) / max(len(a), 1)


def wer(a: str, b: str) -> float:
    a, b = _norm(a).split(), _norm(b).split()
    return 0.0 if a == b else _lev(a, b) / max(len(a), 1)


# --- live wiring (IN-TEST ONLY; env from process, never committed) ---

def _live_conf():
    base = os.environ["OPENWEBUI_BASE_URL"].rstrip("/") + "/v1"
    return {"base_url": base, "model": VISION_MODEL, "adapter": "qwen-vl-ocr",
            "supports_ocr_extraction": True, "verified": False}


def _live_app(token: str):
    return create_ocr_app(config=_live_conf(), token=token)


def _live_key() -> str:
    return os.environ["OPENWEBUI_API_KEY"]


def _run(coro):
    return asyncio.run(coro)


# --- Phase 1: config audit ---

def test_T101_defaults_fail_closed(monkeypatch):
    """Missing OCR_* config must stay fail-closed (never silently capable)."""
    if not OCR_PKG:
        pytest.skip("needs ocr service package")
    from ocr.engine import defaults as D
    monkeypatch.delenv("OCR_CAPABILITY_CONFIRMED", raising=False)
    monkeypatch.delenv("OCR_BASE_URL", raising=False)
    cfg = D.ocr_config()
    assert cfg["supports_ocr_extraction"] is None
    assert cfg["verified"] is False
    # The default local adapter is unconfirmed until the operator confirms
    # capability (note names the confirm gate; legacy third-party adapters
    # keep the UNVERIFIED marker instead).
    note = cfg.get("note", "")
    assert ("CONFIRMED" in note) or ("UNVERIFIED" in note)


# --- Phase 2: positive battery, REAL inference ---

@needs_live
def test_L201_png_text_page():
    png = _png(PAGE1_LINES)
    ex = QwenVLOCRExtractor(base_url=_live_conf()["base_url"], model=VISION_MODEL,
                            api_key=_live_key(), timeout=120.0)
    res = _run(ex.extract([png], model=VISION_MODEL, mime_type="image/png"))
    truth = " ".join(PAGE1_LINES)
    print(f"[L201] cer={cer(truth, res.text):.3f} wer={wer(truth, res.text):.3f}")
    assert "tollma ocr 123" in _norm(res.text)
    # GLM-Flash pads the JSON text field nondeterministically: strict on
    # content presence, lenient on verbatim-ness; exact CER/WER recorded.
    assert cer(truth, res.text) <= 0.50
    assert res.reading_order == [1] and len(res.pages) == 1
    assert res.provenance.method == "ocr"
    assert res.provenance.model == VISION_MODEL
    assert res.provenance.adapter == "qwen-vl-ocr"
    assert res.pages[0].blocks, "must return layout blocks, not bare text"


@needs_live
def test_L202_jpeg_text_page():
    from PIL import Image
    jpg = _png(PAGE1_LINES)
    img = Image.open(io.BytesIO(jpg))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    ex = QwenVLOCRExtractor(base_url=_live_conf()["base_url"], model=VISION_MODEL,
                            api_key=_live_key(), timeout=120.0)
    res = _run(ex.extract([buf.getvalue()], model=VISION_MODEL, mime_type="image/jpeg"))
    truth = " ".join(PAGE1_LINES)
    print(f"[L202] cer={cer(truth, res.text):.3f} wer={wer(truth, res.text):.3f}")
    assert "tollma ocr 123" in _norm(res.text)
    # JPEG artifacts add misreads; strict on content, lenient verbatim (as L201).
    assert cer(truth, res.text) <= 0.50


@needs_live
def test_L203_multipage_text_plus_table():
    p1, p2 = _png(PAGE1_LINES), _table_png()
    svc = ExtractionService(
        QwenVLOCRExtractor(base_url=_live_conf()["base_url"], model=VISION_MODEL,
                           api_key=_live_key(), timeout=180.0),
        model=VISION_MODEL, supports_ocr_extraction=True)
    (item,) = _run(svc.extract_documents(
        [ExtractInput(doc_id="multi", images=[p1, p2], mime_type="image/png")]))
    assert item.status == "ok", item.error
    res = item.result
    assert res.reading_order == [1, 2]
    assert "tollma ocr 123" in _norm(res.text)
    flat = [c for t in res.tables for r in t.rows for c in r]
    assert "Ada" in flat and "100" in flat, f"table cells missing: {res.tables}"
    print(f"[L203] pages={len(res.pages)} tables={len(res.tables)} conf={res.confidence}")


@needs_live
def test_L204_backend_end_to_end_image():
    """Backend ingest -> OcrClient -> REAL ocr app -> vision model."""
    token = "test-token-" + uuid.uuid4().hex
    app = _live_app(token)
    client = OcrClient(base_url="http://ocr-test", token=token,
                       transport=httpx.ASGITransport(app=app))
    png = _png(PAGE1_LINES + ["Extra line for/backend e2e coverage."])
    res = _run(ING.ingest_document(filename="scan.png", content_type="image/png",
                                   data=png, extraction_service=client))
    assert res.status == "ready", res.error
    assert res.method == "ocr" and "tollma ocr 123" in _norm(res.text)
    assert VISION_MODEL in res.model, res.model


@needs_live
def test_L205_native_pdf_never_calls_ocr():
    """Case A on live-shaped input: native-sufficient PDF, OCR must not run."""
    data, _body = _native_pdf()
    class _Exploding:
        async def extract(self, *a, **k):
            raise AssertionError("OCR must not be called for native-sufficient PDF")
    res = _run(ING.ingest_document(filename="doc.pdf", content_type="application/pdf",
                                   data=data, extraction_service=_Exploding()))
    assert res.status == "ready" and res.method == "native-text"
    assert "tollma" in _norm(res.text)


def test_L206_scanned_pdf_fails_explicit_not_fabricated():
    """Backend sends no page images for PDFs (no rasterizer): scanned PDF
    must FAIL closed with empty text, never fabricated content."""
    res = _run(ING.ingest_document(
        filename="scanned.pdf", content_type="application/pdf",
        data=_blank_pdf(), extraction_service=None))
    assert res.status == "failed" and res.text == ""
    assert res.error_code == "MODEL_UNAVAILABLE"


# --- Phase 3: native-vs-OCR routing ---

class _FakeOcrClient:
    def __init__(self, text: str | None = None, fail: bool = False):
        self.calls = 0
        self.text = text
        self.fail = fail

    async def extract(self, documents, idempotency_key=None):
        self.calls += 1
        out = []
        for d in documents:
            if self.fail:
                out.append({"doc_id": d["doc_id"], "status": "failed",
                            "result": None, "error": "provider down",
                            "error_code": "PROVIDER_ERROR"})
            else:
                out.append({"doc_id": d["doc_id"], "status": "ok",
                            "result": {"text": self.text, "pages": [], "tables": [],
                                       "headings": [], "model": "m", "adapter": "fake"},
                            "error": "", "error_code": ""})
        return {"results": out}


_FAKE_OK_TEXT = ("Project ToLLma extracts document text for retrieval. " * 20).strip()


def test_R301_caseA_native_sufficient_no_ocr_call():
    data, _body = _native_pdf()
    fake = _FakeOcrClient(text=_FAKE_OK_TEXT)
    res = _run(ING.ingest_document(filename="doc.pdf", content_type="application/pdf",
                                   data=data, extraction_service=fake))
    assert res.status == "ready" and res.method == "native-text"
    assert fake.calls == 0, "native-sufficient input must not invoke OCR"


def test_R302_caseB_scanned_image_invokes_ocr():
    fake = _FakeOcrClient(text=_FAKE_OK_TEXT)
    res = _run(ING.ingest_document(filename="scan.png", content_type="image/png",
                                   data=_png(PAGE1_LINES), extraction_service=fake))
    assert res.status == "ready" and res.method == "ocr"
    assert fake.calls == 1, "native-insufficient input must invoke OCR exactly once"


@needs_ocr
def test_R303_caseC_mixed_sufficient_native_plus_images_skips_ocr():
    from ocr.engine.adapters import DocumentExtractor, ExtractorMetadata
    from ocr.engine.types import ExtractionProvenance, ExtractionResult, OCRPage

    class _Counting(DocumentExtractor):
        metadata = ExtractorMetadata(name="fake")
        calls = 0

        async def extract(self, images, *, model, mime_type="image/png"):
            type(self).calls += 1
            page = OCRPage(page_no=1, text="x")
            return ExtractionResult(
                text="x", pages=[page], reading_order=[1], headings=[],
                paragraphs=[], tables=[], confidence=1.0, metadata={},
                provenance=ExtractionProvenance(method="ocr", model="m",  # type: ignore[arg-type]
                                                adapter="fake", page_count=1))

        async def health(self):
            from ocr.engine.adapters import ExtractorHealth
            return ExtractorHealth(ok=True, latency_ms=1.0)

    _Counting.calls = 0
    svc = ExtractionService(_Counting(), model="m", supports_ocr_extraction=True)
    (item,) = _run(svc.extract_documents(
        [ExtractInput(doc_id="d", native_text=_FAKE_OK_TEXT, images=[b"img"])]))
    assert item.status == "ok"
    assert item.result.provenance.method == "native-text"
    assert _Counting.calls == 0


def test_R304_caseD_ocr_failure_explicit_retry_safe():
    fake = _FakeOcrClient(fail=True)
    kw = dict(filename="scan.png", content_type="image/png", data=_png(PAGE1_LINES))
    first = _run(ING.ingest_document(extraction_service=fake, **kw))
    assert first.status == "failed" and first.text == ""
    assert first.error_code == "PROVIDER_ERROR"
    second = _run(ING.ingest_document(extraction_service=fake, **kw))
    assert second.status == "failed" and second.text == ""  # retry: same verdict
    assert fake.calls == 2, "failures must not be cached as replayable success"


# --- Phase 4: negative inputs ---

def test_N401_empty_bytes_rejected():
    with pytest.raises(ValidationError):
        ING.validate_file("a.txt", "text/plain", b"")


def test_N402_zero_length_is_empty():
    with pytest.raises(ValidationError):
        ING.validate_file("a.png", "image/png", bytes())


def test_N403_wrong_extension_rejected():
    with pytest.raises(ValidationError):
        ING.validate_file("evil.exe", None, b"MZ" + b"\x00" * 64)


def test_N404_mime_mismatch_rejected():
    with pytest.raises(ValidationError):
        ING.validate_file("x.png", "image/png", b"%PDF-1.4 fake")


def test_N405_unsupported_type_rejected():
    with pytest.raises(ValidationError):
        ING.validate_file("a.zip", "application/zip", b"PK\x03\x04" + b"\x00" * 64)


def test_N406_encrypted_pdf_fails_closed():
    res = _run(ING.ingest_document(filename="enc.pdf", content_type="application/pdf",
                                   data=_encrypted_pdf(), extraction_service=None))
    assert res.status == "failed" and res.text == ""


def test_N407_truncated_pdf_fails_closed():
    res = _run(ING.ingest_document(filename="t.pdf", content_type="application/pdf",
                                   data=b"%PDF-1.4\ntrailer<</Root>>>" + b"\x00" * 50,
                                   extraction_service=None))
    assert res.status == "failed" and res.text == ""


def test_N408_bad_encoding_txt_latin1_fallback():
    """_decode falls back to latin-1 (documented): content preserved as text."""
    data = ("alpha " * 60).encode() + b"\xff\xfe invalid"
    res = _run(ING.ingest_document(filename="n.txt", content_type="text/plain",
                                   data=data))
    assert res.status == "ready" and "alpha" in res.text


def test_N409_size_limit_over_rejected_at_allowed(monkeypatch):
    monkeypatch.setenv("KB_MAX_DOC_BYTES", "10")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError):
            ING.validate_file("a.txt", "text/plain", b"0123456789X")  # 11 > 10
        meta = ING.validate_file("a.txt", "text/plain", b"0123456789")  # == limit ok
        assert meta.size_bytes == 10
    finally:
        get_settings.cache_clear()


def test_N410_empty_page_pdf_fails_closed():
    res = _run(ING.ingest_document(filename="blank.pdf",
                                   content_type="application/pdf",
                                   data=_blank_pdf(), extraction_service=None))
    assert res.status == "failed" and res.text == ""


def test_N411_shapes_only_pdf_fails_closed():
    res = _run(ING.ingest_document(filename="shapes.pdf",
                                   content_type="application/pdf",
                                   data=_shapes_pdf(), extraction_service=None))
    assert res.status == "failed" and res.text == ""


def test_N412_malformed_image_routes_not_crash():
    fake = _FakeOcrClient(fail=True)
    res = _run(ING.ingest_document(
        filename="bad.png", content_type="image/png",
        data=b"\x89PNG\r\n\x1a\n" + b"garbage" * 100, extraction_service=fake))
    assert fake.calls == 1 and res.status == "failed" and res.text == ""


def test_N413_big_dimension_png_no_local_decode():
    """48MP solid PNG (small file): passes validation untouched — nothing in
    the path decodes pixels locally, so no local decompression-bomb surface."""
    from PIL import Image
    img = Image.new("RGB", (8000, 6000), "white")
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=9)
    data = buf.getvalue()
    assert len(data) < 500_000, f"fixture not small: {len(data)}"
    fake = _FakeOcrClient(text=_FAKE_OK_TEXT)
    res = _run(ING.ingest_document(filename="big.png", content_type="image/png",
                                   data=data, extraction_service=fake))
    assert fake.calls == 1 and res.status == "ready"


def test_N414_path_traversal_filename_sanitized():
    meta = ING.validate_file("../../etc/passwd.png", "image/png",
                             b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    assert "/" not in meta.filename and meta.filename == "passwd.png"


def test_N415_polyglot_pdf_header_plus_script_fails_closed():
    res = _run(ING.ingest_document(
        filename="p.pdf", content_type="application/pdf",
        data=b"%PDF-1.4\n<script>alert(1)</script>" + b"\x00" * 100,
        extraction_service=None))
    assert res.status == "failed" and res.text == ""


# --- Phase 5: OCR failure modes (hermetic) ---

@needs_ocr
def test_F501_dead_provider_unavailable():
    ex = QwenVLOCRExtractor(base_url="http://127.0.0.1:9", model="m",
                            timeout=2.0)
    from ocr.engine.types import ExtractionUnavailableError
    with pytest.raises(ExtractionUnavailableError):
        _run(ex.extract([b"x"], model="m"))


def _mock_engine(handler, **kw):
    assert OCR_PKG
    ex = QwenVLOCRExtractor(base_url="http://mock", model="m",
                            transport=httpx.MockTransport(handler))
    return ExtractionService(ex, model="m", supports_ocr_extraction=True, **kw)


def _vision_ok(payload: dict):
    import json
    def h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [
            {"message": {"content": json.dumps(payload)}}]})
    return h


@needs_ocr
def test_F502_bad_credentials_provider_error():
    def h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid api key")
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("PROVIDER_ERROR")


@needs_ocr
def test_F503_timeout_maps_unavailable():
    def h(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow provider")
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("MODEL_UNAVAILABLE")


@needs_ocr
def test_F504_malformed_output_provider_error():
    def h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [
            {"message": {"content": "definitely not json"}}]})
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("PROVIDER_ERROR")


@needs_ocr
def test_F505_missing_pages_provider_error():
    def h(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("PROVIDER_ERROR")


@needs_ocr
def test_F509_transient_401_recovered_by_single_retry(monkeypatch):
    """Live evidence 2026-11-09: gateway intermittently 401s valid creds."""
    import json as _json
    from ocr.engine import adapters as _a
    monkeypatch.setattr(_a, "_RETRY_DELAY_S", 0)
    calls = []
    payload = {"text": "Hi", "blocks": [], "tables": [], "confidence": 0.9}

    def h(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(401, text='{"detail":"Not authenticated"}')
        return httpx.Response(200, json={"choices": [
            {"message": {"content": _json.dumps(payload)}}]})

    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "ok" and item.result.text == "Hi"
    assert len(calls) == 2


@needs_ocr
def test_F510_prose_then_json_recovered_by_single_retry(monkeypatch):
    """Live evidence 2026-11-09: vision model sometimes emits prose, not JSON."""
    import json as _json
    from ocr.engine import adapters as _a
    monkeypatch.setattr(_a, "_RETRY_DELAY_S", 0)
    calls = []
    payload = {"text": "Hi", "blocks": [], "tables": [], "confidence": 0.9}

    def h(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json={"choices": [
                {"message": {"content": "Got it, here is the transcription..."}}]})
        return httpx.Response(200, json={"choices": [
            {"message": {"content": _json.dumps(payload)}}]})

    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "ok" and item.result.text == "Hi"
    assert len(calls) == 2


@needs_ocr
def test_F511_nonretryable_400_fails_without_retry():
    calls = []

    def h(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text="bad request")
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("PROVIDER_ERROR")
    assert len(calls) == 1, "400 must not be retried"


@needs_ocr
def test_F512_persistent_401_fails_closed_after_one_retry(monkeypatch):
    from ocr.engine import adapters as _a
    monkeypatch.setattr(_a, "_RETRY_DELAY_S", 0)
    calls = []

    def h(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401, text="bad creds")
    svc = _mock_engine(h)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed" and item.error_code.endswith("PROVIDER_ERROR")
    assert len(calls) == 2, "exactly one retry, then fail closed"


@needs_ocr
def test_F506_partial_batch_one_bad_doc():
    payload = {"text": "Hi", "blocks": [], "tables": [], "confidence": 0.9}
    svc = _mock_engine(_vision_ok(payload))
    items = _run(svc.extract_documents([
        ExtractInput(doc_id="good", images=[b"img"]),
        ExtractInput(doc_id="bad", images=[], native_text="tiny"),
    ]))
    assert [i.status for i in items] == ["ok", "failed"]
    assert items[0].result.text == "Hi" and items[1].error_code


@needs_ocr
def test_F507_restart_recovery_clean_reextract():
    """Idempotency store is in-process: a restart loses replays but a fresh
    engine re-extracts cleanly to an equal result (no corruption)."""
    from ocr.engine.adapters import DocumentExtractor, ExtractorMetadata
    from ocr.engine.types import ExtractionProvenance, ExtractionResult, OCRPage

    class _Echo(DocumentExtractor):
        metadata = ExtractorMetadata(name="echo")

        async def extract(self, images, *, model, mime_type="image/png"):
            page = OCRPage(page_no=1, text=f"echo:{len(images[0])}")
            return ExtractionResult(
                text=page.text, pages=[page], reading_order=[1], headings=[],
                paragraphs=[], tables=[], confidence=1.0, metadata={},
                provenance=ExtractionProvenance(method="ocr", model="m",  # type: ignore[arg-type]
                                                adapter="echo", page_count=1))

        async def health(self):
            from ocr.engine.adapters import ExtractorHealth
            return ExtractorHealth(ok=True, latency_ms=1.0)

    doc = ExtractInput(doc_id="d", images=[b"12345"])
    svc1 = ExtractionService(_Echo(), model="m", supports_ocr_extraction=True)
    (first,) = _run(svc1.extract_documents([doc], idempotency_key="k"))
    (replay,) = _run(svc1.extract_documents([doc], idempotency_key="k"))
    assert (first.result.text == replay.result.text == "echo:5")
    svc2 = ExtractionService(_Echo(), model="m", supports_ocr_extraction=True)
    (after,) = _run(svc2.extract_documents([doc], idempotency_key="k"))
    assert after.status == "ok" and after.result.text == first.result.text


@needs_ocr
def test_F508_ready_reflects_capability_no_leak():
    from fastapi.testclient import TestClient
    anon = TestClient(create_ocr_app(
        config={"base_url": "http://mock", "model": "qwen-vl-ocr",
                "adapter": "fake", "supports_ocr_extraction": None,
                "verified": False}, token="t"))
    r = anon.get("/ready")
    assert r.status_code == 503 and "model" not in r.json()
    authed = {"Authorization": "Bearer t"}
    r = anon.get("/ready", headers=authed)
    assert r.status_code == 503 and r.json()["model"] == "qwen-vl-ocr"
    ready_app = TestClient(create_ocr_app(
        config={"base_url": "http://mock", "model": "qwen-vl-ocr",
                "adapter": "fake", "supports_ocr_extraction": True,
                "verified": False}, token="t"))
    r = ready_app.get("/ready", headers=authed)
    assert r.status_code == 200 and r.json()["ready"] is True


# --- Phase 6: security ---

@needs_ocr
def test_S601_internal_auth_matrix():
    from fastapi.testclient import TestClient
    client = TestClient(create_ocr_app(
        config={"base_url": "http://mock", "model": "m", "adapter": "fake",
                "supports_ocr_extraction": True, "verified": False},
        token="ocr-secret"))
    assert client.get("/health").status_code == 200  # liveness open
    assert client.post("/v1/extract", json={"documents": []}).status_code == 401
    bad = {"Authorization": "Bearer wrong"}
    assert client.post("/v1/extract", json={"documents": []},
                       headers=bad).status_code == 401
    assert client.get("/v1/models").status_code == 401
    good = {"Authorization": "Bearer ocr-secret"}
    assert client.get("/v1/models", headers=good).status_code == 200


def test_S602_storage_traversal_rejected_without_disk_touch():
    with pytest.raises(ValidationError):
        ATT.read_bytes("../evil.bin")
    with pytest.raises(ValidationError):
        ATT.read_bytes("/etc/passwd")


def test_S603_no_temp_residue(monkeypatch, tmp_path):
    """Hermetic pipeline stages must not leave files in the temp dir."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    fake = _FakeOcrClient(text=_FAKE_OK_TEXT)
    _run(ING.ingest_document(filename="a.txt", content_type="text/plain",
                             data=b"alpha " * 60, extraction_service=fake))
    _run(ING.ingest_document(filename="s.png", content_type="image/png",
                             data=_png(PAGE1_LINES), extraction_service=fake))
    assert list(tmp_path.iterdir()) == [], "temp residue left behind"


@needs_ocr
def test_S604_request_isolation_no_cross_read():
    from ocr.engine.adapters import DocumentExtractor, ExtractorMetadata
    from ocr.engine.types import ExtractionProvenance, ExtractionResult, OCRPage

    class _Echo(DocumentExtractor):
        metadata = ExtractorMetadata(name="echo")

        async def extract(self, images, *, model, mime_type="image/png"):
            page = OCRPage(page_no=1, text=f"echo:{images[0][:8].hex()}")
            return ExtractionResult(
                text=page.text, pages=[page], reading_order=[1], headings=[],
                paragraphs=[], tables=[], confidence=1.0, metadata={},
                provenance=ExtractionProvenance(method="ocr", model="m",  # type: ignore[arg-type]
                                                adapter="echo", page_count=1))

        async def health(self):
            from ocr.engine.adapters import ExtractorHealth
            return ExtractorHealth(ok=True, latency_ms=1.0)

    svc = ExtractionService(_Echo(), model="m", supports_ocr_extraction=True)
    items = _run(svc.extract_documents([
        ExtractInput(doc_id="a", images=[b"A" * 16]),
        ExtractInput(doc_id="b", images=[b"B" * 16]),
    ]))
    by_id = {i.doc_id: i for i in items}
    assert by_id["a"].result.text != by_id["b"].result.text
    assert "41" * 4 in by_id["a"].result.text  # 'A' == 0x41
    assert "42" * 4 in by_id["b"].result.text  # 'B' == 0x42


@needs_ocr
def test_S605_error_secrecy_truncation_no_key_leak():
    secret = "sk-secret-XYZ-123"
    ex = QwenVLOCRExtractor(base_url="http://mock", model="m", api_key=secret,
                            transport=httpx.MockTransport(
                                lambda r: httpx.Response(500, text="boom" * 2000)))
    svc = ExtractionService(ex, model="m", supports_ocr_extraction=True)
    (item,) = _run(svc.extract_documents([ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed"
    assert secret not in item.error and len(item.error) <= 500
    from fastapi.testclient import TestClient
    client = TestClient(create_ocr_app(
        config={"base_url": "http://mock", "model": "m", "adapter": "fake",
                "supports_ocr_extraction": True, "verified": False},
        token="real-token-abc"))
    body = client.post("/v1/extract", json={"documents": []},
                       headers={"Authorization": "Bearer wrong"}).text
    assert "real-token-abc" not in body
