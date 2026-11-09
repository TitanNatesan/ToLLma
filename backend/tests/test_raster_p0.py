"""PDF page rasterization + per-page OCR routing (P0).

Covers: native-only PDF (zero OCR calls), scanned PDF (OCR per image
page), mixed PDF (per-page method split, order, no dup chunks),
corrupt/encrypted/cap fail-closed, DPI config, per-page timeout shape,
and render-hygiene (in-memory, no disk residue).
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import tempfile

from tollms.services.kb import ingestion as ING
from tollms.services.kb import raster as RASTER

NATIVE_MARKER = "Native contract clause alpha beta gamma delta."
OCR_MARKER_A = "Optical transcript invoice total epsilon zeta."
OCR_MARKER_B = "Optical transcript packing list theta iota kappa."


def _run(coro):
    return asyncio.run(coro)


def _native_pdf(page_bodies: list[str]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    for body in page_bodies:
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.multi_cell(0, 8, body)
    return bytes(pdf.output())


def _scan_png(marker: str) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (900, 500), "white")
    d = ImageDraw.Draw(img)
    for i in range(12):
        d.text((20, 20 + 38 * i), f"{marker} line {i}", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _scanned_pdf(n: int, markers: list[str] | None = None) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    for i in range(n):
        marker = (markers[i] if markers and i < len(markers) else OCR_MARKER_A)
        pdf.add_page()
        pdf.image(io.BytesIO(_scan_png(marker)), x=10, y=10, w=180)
    return bytes(pdf.output())


def _mixed_pdf() -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.multi_cell(0, 8, (NATIVE_MARKER + " ") * 14)
    pdf.add_page()
    pdf.image(io.BytesIO(_scan_png(OCR_MARKER_B)), x=10, y=10, w=180)
    return bytes(pdf.output())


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


class _FakeOcr:
    """OCR stub returning one sufficient page per input image, in order."""

    def __init__(self, markers: list[str] | None = None, fail: bool = False):
        self.markers = markers
        self.fail = fail
        self.calls: list[list[dict]] = []

    async def extract(self, documents, idempotency_key=None):
        self.calls.append(documents)
        out = []
        for d in documents:
            n = len(d["images_b64"])
            if self.fail:
                out.append({"doc_id": d["doc_id"], "status": "failed",
                            "result": None, "error": "provider down",
                            "error_code": "PROVIDER_ERROR"})
                continue
            pages = []
            for i in range(n):
                marker = (self.markers[i] if self.markers and i < len(self.markers)
                          else OCR_MARKER_A)
                pages.append({"page_no": i + 1, "text": (marker + " ") * 14,
                              "confidence": 0.97})
            out.append({"doc_id": d["doc_id"], "status": "ok",
                        "result": {"text": "\n\n".join(p["text"] for p in pages),
                                   "pages": pages, "tables": [], "headings": [],
                                   "model": "fake-ocr", "adapter": "fake"},
                        "error": "", "error_code": ""})
        return {"results": out}


def _ingest(**kw):
    return _run(ING.ingest_document(**kw))


# --- routing ---

def test_native_only_pdf_zero_ocr_calls():
    body = (NATIVE_MARKER + " ") * 14
    fake = _FakeOcr()
    res = _ingest(filename="doc.pdf", content_type="application/pdf",
                  data=_native_pdf([body, body]), extraction_service=fake)
    assert res.status == "ready", res.error
    assert res.method == "native-text"
    assert fake.calls == [], "native-sufficient PDF must not invoke OCR"
    assert [p["page_no"] for p in res.pages] == [1, 2]
    assert all(p["method"] == "native-text" for p in res.pages)
    assert NATIVE_MARKER in res.text


def test_scanned_pdf_ocr_per_image_page():
    fake = _FakeOcr(markers=[OCR_MARKER_A, OCR_MARKER_B])
    res = _ingest(filename="scan.pdf", content_type="application/pdf",
                  data=_scanned_pdf(2), extraction_service=fake)
    assert res.status == "ready", res.error
    assert res.method == "ocr"
    assert len(fake.calls) == 1, "one OCR call for the whole document"
    images = fake.calls[0][0]["images_b64"]
    assert len(images) == 2, "one image per scanned page"
    for raw in images:  # raster output is real PNG bytes, in memory
        assert base64.b64decode(raw)[:4] == b"\x89PNG"
    assert [p["page_no"] for p in res.pages] == [1, 2]
    assert all(p["method"] == "ocr" for p in res.pages)
    assert OCR_MARKER_A in res.pages[0]["text"]
    assert OCR_MARKER_B in res.pages[1]["text"]
    assert res.text.index(OCR_MARKER_A) < res.text.index(OCR_MARKER_B)


def test_mixed_pdf_per_page_method_split():
    fake = _FakeOcr(markers=[OCR_MARKER_B])
    res = _ingest(filename="mix.pdf", content_type="application/pdf",
                  data=_mixed_pdf(), extraction_service=fake)
    assert res.status == "ready", res.error
    assert res.method == "mixed"
    assert len(fake.calls) == 1
    assert len(fake.calls[0][0]["images_b64"]) == 1, "only the image page rasterizes"
    assert [p["page_no"] for p in res.pages] == [1, 2], "order preserved"
    assert res.pages[0]["method"] == "native-text"
    assert NATIVE_MARKER in res.pages[0]["text"]
    assert res.pages[1]["method"] == "ocr"
    assert OCR_MARKER_B in res.pages[1]["text"]
    assert res.text.index(NATIVE_MARKER) < res.text.index(OCR_MARKER_B)
    assert len({p["page_no"] for p in res.pages}) == 2, "no duplicate chunks"


def test_unrenderable_page_partial_not_wholedoc_failure(monkeypatch):
    real = RASTER.render_pdf_pages

    def _patched(data, pages=None, **kw):
        return [r if r.page_no != 3 else RASTER.PageRender(
            page_no=3, ok=False, error="boom") for r in real(data, pages=pages, **kw)]

    monkeypatch.setattr(RASTER, "render_pdf_pages", _patched)
    body = (NATIVE_MARKER + " ") * 14
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.multi_cell(0, 8, body)
    for _ in range(2):
        pdf.add_page()
        pdf.image(io.BytesIO(_scan_png(OCR_MARKER_A)), x=10, y=10, w=180)
    fake = _FakeOcr(markers=[OCR_MARKER_A])
    res = _ingest(filename="part.pdf", content_type="application/pdf",
                  data=bytes(pdf.output()), extraction_service=fake)
    assert res.status == "ready", res.error
    assert res.method == "mixed"
    assert [p["page_no"] for p in res.pages] == [1, 2, 3]
    assert res.pages[2]["text"] == "" and res.pages[2]["error"] == "boom"


def test_ocr_failure_fails_closed():
    fake = _FakeOcr(fail=True)
    res = _ingest(filename="scan.pdf", content_type="application/pdf",
                  data=_scanned_pdf(1), extraction_service=fake)
    assert res.status == "failed" and res.text == ""
    assert res.error_code == "PROVIDER_ERROR"


# --- fail-closed limits ---

def test_corrupt_pdf_fails_closed():
    fake = _FakeOcr()
    res = _ingest(filename="t.pdf", content_type="application/pdf",
                  data=b"%PDF-1.4\ntrailer<</Root>>>" + b"\x00" * 50,
                  extraction_service=fake)
    assert res.status == "failed" and res.text == ""
    assert fake.calls == []


def test_encrypted_pdf_fails_closed():
    fake = _FakeOcr()
    res = _ingest(filename="enc.pdf", content_type="application/pdf",
                  data=_encrypted_pdf(), extraction_service=fake)
    assert res.status == "failed" and res.text == ""


def test_blank_pdf_without_service_fails_closed():
    res = _ingest(filename="blank.pdf", content_type="application/pdf",
                  data=_blank_pdf(), extraction_service=None)
    assert res.status == "failed" and res.text == ""
    assert res.error_code == "MODEL_UNAVAILABLE"


def test_page_cap_enforced(monkeypatch):
    monkeypatch.setenv("PDF_RASTER_MAX_PAGES", "2")
    assert RASTER.raster_max_pages() == 2
    fake = _FakeOcr()
    res = _ingest(filename="big.pdf", content_type="application/pdf",
                  data=_scanned_pdf(3), extraction_service=fake)
    assert res.status == "failed" and res.text == ""
    assert "exceeds max 2" in res.error
    assert fake.calls == []
    capped = RASTER.render_pdf_pages(_scanned_pdf(3), pages=[1, 2, 3],
                                     max_pages=2)
    assert [r.ok for r in capped] == [True, True, False]


# --- raster unit ---

def test_dpi_config_sizes_and_clamp():
    from PIL import Image

    data = _blank_pdf()
    small = RASTER.render_pdf_page(data, 1, dpi=72)
    big = RASTER.render_pdf_page(data, 1, dpi=150)
    assert small.ok and big.ok
    with Image.open(io.BytesIO(small.png)) as a:
        sa = a.size
    with Image.open(io.BytesIO(big.png)) as b:
        sb = b.size
    assert sb[0] > sa[0] and sb[1] > sa[1]
    assert RASTER.raster_dpi() == 150
    assert RASTER._clamp_dpi(999) == RASTER.MAX_DPI
    assert RASTER._clamp_dpi(10) == RASTER.MIN_DPI


def test_raster_dpi_env(monkeypatch):
    monkeypatch.setenv("PDF_RASTER_DPI", "72")
    assert RASTER.raster_dpi() == 72
    monkeypatch.setenv("PDF_RASTER_DPI", "bogus")
    assert RASTER.raster_dpi() == RASTER.DEFAULT_DPI


def test_raster_page_shapes():
    data = _scanned_pdf(2)
    assert RASTER.render_pdf_page(data, 0).ok is False
    bad = RASTER.render_pdf_page(data, 99)
    assert bad.ok is False and bad.error
    assert RASTER.render_pdf_pages(b"", pages=[1])[0].ok is False
    assert RASTER.render_pdf_pages(b"garbage", pages=[1])[0].ok is False
    assert RASTER.render_pdf_pages(b"garbage") == []
    dupes = RASTER.render_pdf_pages(data, pages=[2, 2, 1])
    assert [r.page_no for r in dupes] == [2, 1]
    assert all(r.ok for r in dupes)


def test_per_page_timeout_shape(monkeypatch):
    import time

    def _slow(data, idx, dpi):
        time.sleep(0.5)
        return b"png"

    monkeypatch.setattr(RASTER, "_render_png", _slow)
    res = RASTER.render_pdf_page(_blank_pdf(), 1, timeout_s=0.05)
    assert res.ok is False and "timed out" in res.error


def test_assign_split_fallback_no_dup():
    got = ING._assign_ocr_text("aaa bbb ccc ddd", [], [1, 2])
    assert sorted(got) == [1, 2]
    assert " ".join([got[1][0], got[2][0]]) == "aaa bbb ccc ddd"
    solo = ING._assign_ocr_text("only page", [], [7])
    assert solo == {7: ("only page", None)}


def test_cleanup_no_residue():
    data = _scanned_pdf(2)
    before_tmp = set(os.listdir(tempfile.gettempdir()))
    before_cwd = set(os.listdir(os.getcwd()))
    assert all(r.ok for r in RASTER.render_pdf_pages(data))
    assert RASTER.render_pdf_pages(b"garbage", pages=[1])[0].ok is False
    assert set(os.listdir(tempfile.gettempdir())) == before_tmp
    assert set(os.listdir(os.getcwd())) == before_cwd
