"""P0.5 live OCR verification (backend/ only): real pipeline, no extractor mocks.

Run isolated: ``TOLLMS_TEST_DB=tollms_test_ocr VALKEY_DB=14 POSTGRES_HOST=localhost
VALKEY_HOST=localhost .venv/bin/python -m pytest tests/test_ocr_p05_live.py``

Conventions: native-text assertions run hermetic (no network). Anything touching
the INFRA ocr service resolves it via ``OCR_LIVE_URL`` or ``docker inspect``
and **skips** when unreachable, so CI without infra stays green. The extractor
is NEVER faked: scanned/image inputs go through the real
``ingest_document`` + real ``OcrClient`` and the test records the exact
fail-closed behavior.
"""

import asyncio
import io
import os
import struct
import subprocess
import zlib

import httpx
import pytest

from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.services.kb import ingestion as I
from tollms.services.ocr.client import OcrClient

LIVE = os.environ.get("OCR_LIVE_URL", "")


def _discover_ocr_base() -> str | None:
    """INFRA ocr base URL from env or container IP; None when unreachable."""
    candidates = [LIVE] if LIVE else []
    try:
        out = subprocess.run(
            ["docker", "inspect", "tollms-ocr",
             "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"],
            capture_output=True, text=True, timeout=10)
        ip = out.stdout.strip()
        if ip:
            candidates.append(f"http://{ip}:8003")
    except Exception:
        pass
    for base in candidates:
        try:
            r = httpx.get(base + "/health", timeout=3)
            if r.status_code == 200:
                return base
        except Exception:
            continue
    return None


def _internal_token() -> str:
    if os.environ.get("INTERNAL_OCR_TOKEN"):
        return os.environ["INTERNAL_OCR_TOKEN"]
    for path in ("/home/ond/Projects/ToLLms/.env", "../.env", ".env"):
        try:
            with open(path) as f:
                for line in f:
                    if line.startswith("INTERNAL_OCR_TOKEN="):
                        return line.split("=", 1)[1].strip()
        except OSError:
            continue
    return ""


def _minipdf(pages: list[str]) -> bytes:
    """Hand-built text PDF (stdlib only): one Helvetica text stream per page."""
    objs: list[bytes] = []
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")          # 1
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())  # 2
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")  # 3
    for i, text in enumerate(pages):
        _pageno, fontno, streamno = 4 + i * 2, 3, 5 + i * 2
        objs.append(  # page
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {fontno} 0 R >> >> "
            f"/Contents {streamno} 0 R >>".encode())
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        # One Tj per line keeps pypdf reading order == written order.
        ops = "".join(
            f"BT /F1 12 Tf 72 {720 - n * 16} Td ({line}) Tj ET\n"
            for n, line in enumerate(esc.split("\n")))
        objs.append(f"<< /Length {len(ops.encode())} >>\nstream\n{ops}endstream".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def _blank_pdf() -> bytes:
    """Valid %PDF with one blank page (no text): the scanned-PDF shape."""
    from pypdf import PdfWriter
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.write(buf)
    return buf.getvalue()


def _png(color: tuple[int, int, int] = (255, 0, 0)) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(color) * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _jpeg() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buf, format="JPEG")
    return buf.getvalue()


def _run(**kw):
    return asyncio.run(I.ingest_document(**kw))


# ---------------------------------------------------------------- config state


def test_ocr_inference_config_missing_fail_closed(monkeypatch):
    """Simulated unwired deployment: with no vision endpoint configured the
    client keeps the compose-DNS default (fail-closed, no host route).

    monkeypatch: the compose .env now wires production OCR_* values ambiently;
    hermetic tests must simulate absence explicitly instead of asserting it.
    """
    for var in ("OCR_API_KEY", "OCR_BASE_URL", "OCR_MODEL",
                "OCR_CAPABILITY_CONFIRMED"):
        monkeypatch.delenv(var, raising=False)
    assert os.environ.get("OCR_API_KEY", "") == "", "OCR_API_KEY must stay empty in test env"
    assert not os.environ.get("OCR_BASE_URL"), "no vision endpoint wired for OCR"
    assert not os.environ.get("OCR_MODEL"), "no OCR model selected"
    assert not os.environ.get("OCR_CAPABILITY_CONFIRMED"), "capability must stay unconfirmed"
    client = OcrClient()
    assert client._base_url == "http://ocr:8003"  # compose-DNS default, no host route


def test_infra_ocr_reports_verified_and_ready():
    """Local PaddleOCR wiring: the INFRA ocr service serves the local
    pp-ocrv5-mobile bundle (adapter paddleocr-local) with capability True
    and /ready 200 after warmup (verified=True once the engine warmed).
    No extraction calls here (identity + readiness only)."""
    base = _discover_ocr_base()
    if base is None:
        pytest.skip("INFRA ocr unreachable from host")
    tok = _internal_token()
    assert tok, "INTERNAL_OCR_TOKEN required to query INFRA ocr"
    models = httpx.get(base + "/v1/models",
                       headers={"Authorization": f"Bearer {tok}"}, timeout=10).json()
    assert models[0]["model"] == "pp-ocrv5-mobile"
    assert models[0]["adapter"] == "paddleocr-local"
    assert models[0]["supports_ocr_extraction"] is True  # OCR_CAPABILITY_CONFIRMED=true
    assert models[0]["verified"] is True  # warmup-verified local engine
    r = httpx.get(base + "/ready", headers={"Authorization": f"Bearer {tok}"}, timeout=10)
    assert r.status_code == 200 and r.json()["ready"] is True


# ------------------------------------------------------- native path (hermetic)


FILLER = ("The quick brown fox jumps over the lazy dog near the riverbank. " * 12)


def test_native_single_page_pdf_content_and_provenance():
    body = ("Project ToLLma extracts document text for retrieval. " * 10 + FILLER)
    res = _run(filename="report.pdf", content_type="application/pdf",
               data=_minipdf([body]))
    assert res.status == "ready", res.error
    assert res.method == "native-text"
    assert res.model == "native-text:native-text"
    assert "Project ToLLma extracts document text" in res.text
    assert res.pages != [] and len(res.pages) == 1  # per-page native provenance
    assert res.pages[0].get("method", "native-text") in ("native-text", "")
    assert res.tables == []  # native path preserves no structured tables (OCR-only)
    assert res.source.content_hash != ""


def test_native_multipage_reading_order():
    pages = [(f"PAGE {n} MARKER " + FILLER) for n in (1, 2, 3)]
    res = _run(filename="multi.pdf", content_type="application/pdf", data=_minipdf(pages))
    assert res.status == "ready", res.error
    idx = [res.text.index(f"PAGE {n} MARKER") for n in (1, 2, 3)]
    assert idx == sorted(idx), "reading order must follow page order"


def test_native_table_rows_present_but_unstructured():
    rows = ["name | role | team"] + [f"member{i} | engineer | blue " + ("x" * 20) for i in range(8)]
    res = _run(filename="roster.pdf", content_type="application/pdf",
               data=_minipdf(["\n".join(rows) + "\n" + FILLER]))
    assert res.status == "ready", res.error
    for row in rows[:3]:
        assert row.split("|")[0].strip() in res.text
    assert res.tables == [], "native path preserves no structured tables (OCR-only)"


# --------------------------------------- scanned/image through REAL pipeline


def test_scanned_pdf_without_service_is_model_unavailable():
    res = _run(filename="scan.pdf", content_type="application/pdf", data=_blank_pdf())
    assert res.status == "failed"
    assert res.method == "ocr"
    assert res.error_code == "MODEL_UNAVAILABLE"
    assert "no extraction service" in res.error


def test_scanned_pdf_live_service_fails_closed_no_images():
    """Capability is confirmed, so a blank PDF reaches the service and fails
    closed on content (no extractable text) -- VALIDATION_ERROR, never
    fabricated text. The rasterizer sends the rendered blank page (so the
    service runs inference and reports no text); the pre-rasterizer
    "no page images" wire shape no longer applies, but the taxonomy pin --
    empty content is a 422 validation matter, never a 502 provider failure
    -- is unchanged."""
    base = _discover_ocr_base()
    if base is None:
        pytest.skip("INFRA ocr unreachable from host")
    client = OcrClient(base_url=base, token=_internal_token(), timeout=20.0)
    res = _run(filename="scan.pdf", content_type="application/pdf",
               data=_blank_pdf(), extraction_service=client)
    assert res.status == "failed"
    assert res.method == "ocr"
    assert res.error_code == "VALIDATION_ERROR"  # confirmed capability, empty content
    assert "no text detected" in res.error


def test_live_extract_native_shortcut_needs_no_images():
    base = _discover_ocr_base()
    if base is None:
        pytest.skip("INFRA ocr unreachable from host")
    client = OcrClient(base_url=base, token=_internal_token(), timeout=20.0)
    out = asyncio.run(client.extract(
        [{"doc_id": "n1", "images_b64": [], "mime_type": "application/pdf",
          "native_text": "Sufficient native text. " * 30, "content_hash": "h"}]))
    item = out["results"][0]
    assert item["status"] == "ok"
    assert item["result"]["method"] == "native-text"  # wire: flat method/model/adapter


@pytest.mark.parametrize("name,mime,blob", [
    ("photo.png", "image/png", _png()),
    ("photo.jpg", "image/jpeg", _jpeg()),
])
def test_image_without_service_is_model_unavailable(name, mime, blob):
    res = _run(filename=name, content_type=mime, data=blob)
    assert res.status == "failed" and res.method == "ocr"
    assert res.error_code == "MODEL_UNAVAILABLE"


# ------------------------------------------------- malformed/edge rejections


def test_corrupt_pdf_routes_to_ocr_failure_not_indexable():
    res = _run(filename="broken.pdf", content_type="application/pdf",
               data=b"%PDF-1.4 garbage that is not a real document" + b"z" * 64)
    assert res.status == "failed"
    with pytest.raises(ValidationError):
        I.require_indexable(res)


def test_encrypted_pdf_is_not_indexable():
    from pypdf import PdfWriter
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.encrypt("secret")
    w.write(buf)
    res = _run(filename="locked.pdf", content_type="application/pdf", data=buf.getvalue())
    assert res.status == "failed", "encrypted PDF must never flow downstream"
    assert res.error_code in ("MODEL_UNAVAILABLE", "VALIDATION_ERROR")


def test_oversize_unsupported_empty_rejected_exact(monkeypatch):
    with pytest.raises(ValidationError, match="unsupported content type"):
        I.validate_file("run.exe", "application/x-sh", b"MZbinary")
    with pytest.raises(ValidationError, match="content does not match"):
        I.validate_file("fake.pdf", "application/pdf", b"definitely not a pdf header")
    with pytest.raises(ValidationError, match="attachment is empty"):
        I.validate_file("empty.txt", "text/plain", b"")
    monkeypatch.setenv("KB_MAX_DOC_BYTES", "10")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError, match="exceeds 0 MB limit"):
            I.validate_file("big.pdf", "application/pdf", b"%PDF" + b"x" * 100)
    finally:
        get_settings.cache_clear()


# --------------------------------------- partial failure / timeout / ocr-down


def test_batch_partial_failure_per_document_fail_closed():
    good = [("a.txt", "alpha document one. " * 30), ("b.txt", "beta document two. " * 30)]
    results = [_run(filename=n, content_type="text/plain", data=t.encode()) for n, t in good]
    bad = _run(filename="scan.pdf", content_type="application/pdf", data=_blank_pdf())
    assert [r.status for r in results] == ["ready", "ready"]
    assert bad.status == "failed"
    for r in results:
        assert I.require_indexable(r).status == "ready"
    with pytest.raises(ValidationError):
        I.require_indexable(bad)


def test_ocr_service_down_raises_and_indexes_nothing():
    """Dead-port OCR: httpx ConnectError propagates (fail-closed, never indexed)."""
    client = OcrClient(base_url="http://127.0.0.1:9", token="x", timeout=2.0)
    assert client._timeout == 2.0
    with pytest.raises(Exception, match="(?i)connect|refused|unreachable"):
        _run(filename="scan.pdf", content_type="application/pdf",
             data=_blank_pdf(), extraction_service=client)


def test_live_auth_and_validation_edges():
    """Live security edges on the local OCR service: auth required, corrupt
    images fail per-item, oversized batches 422 -- all fail-closed."""
    import base64 as _b64
    base = _discover_ocr_base()
    if base is None:
        pytest.skip("INFRA ocr unreachable from host")
    tok = _internal_token()
    assert tok, "INTERNAL_OCR_TOKEN required to query INFRA ocr"
    doc = {"doc_id": "sec-1", "images_b64": [],
           "mime_type": "image/png", "native_text": "",
           "content_hash": "sec-1"}
    r = httpx.post(base + "/v1/extract", json={"documents": [doc]}, timeout=10)
    assert r.status_code == 401, r.status_code  # no token
    r = httpx.post(base + "/v1/extract", json={"documents": [doc]}, timeout=10,
                   headers={"Authorization": "Bearer wrong-token"})
    assert r.status_code == 401, r.status_code  # bad token
    corrupt = dict(doc, doc_id="sec-corrupt",
                   images_b64=[_b64.b64encode(b"not-an-image" * 4).decode()])
    r = httpx.post(base + "/v1/extract", json={"documents": [corrupt]},
                   timeout=30, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.status_code
    item = r.json()["results"][0]
    assert item["status"] == "failed" and item.get("error_code") == "VALIDATION_ERROR"
    many = [dict(doc, doc_id=f"sec-{i}") for i in range(11)]
    r = httpx.post(base + "/v1/extract", json={"documents": many},
                   timeout=30, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 422, r.status_code  # over the 10-doc batch cap
    print("\nVERIFIED SEC: ocr no/bad token 401, corrupt VALIDATION_ERROR, "
          "11-doc batch 422")


def test_client_has_fixed_timeout_and_no_retry():
    import inspect
    src = inspect.getsource(OcrClient)
    assert "retry" not in src.lower(), "no retry loop: single attempt per call"
    assert OcrClient()._timeout == 120.0
