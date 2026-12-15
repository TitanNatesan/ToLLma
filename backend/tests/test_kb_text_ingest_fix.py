"""DEF-QA-04 pins: native-text documents skip OCR routing and sufficiency floor."""

import asyncio
import io

import pytest
from pypdf import PdfWriter

from tollms.core.exceptions import ValidationError
from tollms.services.kb import ingestion as I

SHORT = b"The quick brown fox jumps over the lazy dog. " * 4
OCR_TEXT = ("Project ToLLma extracts document text for retrieval. " * 20).strip()


def _ingest(**kw):
    return asyncio.run(I.ingest_document(**kw))


class _FakeOcr:
    def __init__(self, text: str = OCR_TEXT):
        self.calls = 0
        self.text = text

    async def extract(self, documents, idempotency_key=None):
        self.calls += 1
        return {"results": [
            {"doc_id": d["doc_id"], "status": "ok",
             "result": {"text": self.text, "pages": [], "tables": [],
                        "headings": [], "model": "m", "adapter": "fake"},
             "error": "", "error_code": ""}
            for d in documents
        ]}


def test_short_txt_ready_native_text() -> None:
    assert len(SHORT) == 180
    res = _ingest(filename="note.txt", content_type="text/plain", data=SHORT)
    assert res.status == "ready", res.error
    assert res.method == "native-text"
    assert res.text == SHORT.decode().strip()
    assert res.error == ""


def test_long_txt_ready_native_text() -> None:
    res = _ingest(filename="long.txt", content_type="text/plain", data=SHORT * 10)
    assert res.status == "ready", res.error
    assert res.method == "native-text"
    assert "quick brown fox" in res.text


def test_whitespace_txt_fails_with_clear_validation_error() -> None:
    res = _ingest(filename="blank.txt", content_type="text/plain", data=b"   \n\t  ")
    assert res.status == "failed"
    assert res.method == "native-text"
    assert res.error_code == "VALIDATION_ERROR"
    assert "no extractable text" in res.error
    assert "OCR" not in res.error


def test_empty_txt_rejected_at_validation_not_ocr() -> None:
    with pytest.raises(ValidationError, match="empty"):
        _ingest(filename="empty.txt", content_type="text/plain", data=b"")


def test_corrupt_native_extraction_fails_clear_validation_error() -> None:
    res = _ingest(
        filename="bad.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        data=b"PK\x03\x04" + b"not-a-zip" * 10,
    )
    assert res.status == "failed"
    assert res.method == "native-text"
    assert res.error_code == "VALIDATION_ERROR"
    assert "no extractable text" in res.error
    assert "OCR" not in res.error


@pytest.mark.parametrize(("filename", "mime", "data"), [
    ("note.md", "text/markdown", b"# Title\n\nShort md note."),
    ("rows.csv", "text/csv", b"name,value\nalpha,1\n"),
])
def test_short_markdown_and_csv_ready(filename, mime, data) -> None:
    res = _ingest(filename=filename, content_type=mime, data=data)
    assert res.status == "ready", res.error
    assert res.method == "native-text"
    assert res.text


def test_force_ocr_txt_does_not_take_native_shortcut() -> None:
    res = _ingest(
        filename="note.txt", content_type="text/plain", data=SHORT,
        force_ocr=True,
    )
    assert res.status == "failed"
    assert res.method == "ocr"
    assert res.error_code == "MODEL_UNAVAILABLE"

    fake = _FakeOcr()
    res_ocr = _ingest(
        filename="note.txt", content_type="text/plain", data=SHORT,
        force_ocr=True, extraction_service=fake,
    )
    assert fake.calls == 1
    assert res_ocr.status == "ready", res_ocr.error
    assert res_ocr.method == "ocr"

    res_native = _ingest(
        filename="note.txt", content_type="text/plain", data=SHORT,
        force_ocr=False,
    )
    assert res_native.status == "ready", res_native.error
    assert res_native.method == "native-text"


def test_image_still_routes_to_ocr() -> None:
    fake = _FakeOcr()
    res = _ingest(
        filename="scan.png",
        content_type="image/png",
        data=b"\x89PNG\r\n\x1a\n" + b"\x00" * 100,
        extraction_service=fake,
    )
    assert fake.calls == 1
    assert res.status == "ready", res.error
    assert res.method == "ocr"


def test_pdf_sufficiency_floor_unchanged() -> None:
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    writer.write(buf)
    res = _ingest(
        filename="blank.pdf",
        content_type="application/pdf",
        data=buf.getvalue(),
        extraction_service=None,
    )
    assert res.status == "failed"
    assert res.method == "ocr"
    assert res.error_code == "MODEL_UNAVAILABLE"
