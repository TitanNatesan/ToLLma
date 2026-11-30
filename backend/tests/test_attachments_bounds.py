"""SEC-08 extraction bounds: zip-bomb guards, nested-zip reject, XXE reject.

Unit-level via engine.extract_text (ValidationError == HTTP 422 at the API
boundary) plus one HTTP upload test proving the 422 surfaces end-to-end.
In-memory zips only; no fixtures on disk beyond the tmp storage dir.
"""

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.services.gateway import attachments as engine

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SS_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _zip(parts: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _docx_xml(*paras: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    return (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'
    ).encode()


def _xlsx_bytes(shared_xml: bytes, sheet_xml: bytes) -> bytes:
    return _zip({
        "xl/sharedStrings.xml": shared_xml,
        "xl/worksheets/sheet1.xml": sheet_xml,
    })


_LEGIT_SHARED = (
    '<?xml version="1.0"?>'
    f'<sst xmlns="{SS_NS}"><si><t>HelloX</t></si></sst>'
).encode()
_LEGIT_SHEET = (
    '<?xml version="1.0"?>'
    f'<worksheet xmlns="{SS_NS}"><sheetData>'
    '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
    "</sheetData></worksheet>"
).encode()


def _pptx_bytes(slide_xml: bytes) -> bytes:
    return _zip({"ppt/slides/slide1.xml": slide_xml})


_LEGIT_SLIDE = (
    '<?xml version="1.0"?>'
    '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
    "<p:txBody><a:p><a:r><a:t>SlideHi</a:t></a:r></a:p></p:txBody></p:sld>"
).encode()

_XXE_DOC = (
    '<?xml version="1.0"?>'
    '<!DOCTYPE w:document [<!ENTITY xxe "pwned">]>'
    f'<w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p>'
    "</w:body></w:document>"
).encode()


# --- legit files still extract (mirrors test_attachments.py:179, no weakening) ---


def test_legit_docx_still_extracts() -> None:
    assert engine.extract_text(_zip({"word/document.xml": _docx_xml("Alpha", "Beta")}), "d.docx") == "Alpha\nBeta"


def test_legit_xlsx_still_extracts() -> None:
    assert "HelloX" in engine.extract_text(_xlsx_bytes(_LEGIT_SHARED, _LEGIT_SHEET), "w.xlsx")


def test_legit_pptx_still_extracts() -> None:
    assert engine.extract_text(_pptx_bytes(_LEGIT_SLIDE), "s.pptx") == "SlideHi"


# --- zip-bomb guards -> ValidationError (HTTP 422 at the boundary) ---


def test_high_ratio_bomb_rejected() -> None:
    blob = b"\0" * (8 * 1024 * 1024)  # ~8KB compressed: ratio ~1000:1
    data = _zip({"word/document.xml": _docx_xml("hi"), "word/media/pad.bin": blob})
    with pytest.raises(ValidationError):
        engine.extract_text(data, "bomb.docx")


def test_many_entries_rejected() -> None:
    parts = {"word/document.xml": _docx_xml("hi")}
    parts.update({f"word/media/f{i}.txt": b"x" for i in range(1100)})
    with pytest.raises(ValidationError):
        engine.extract_text(_zip(parts), "bomb.docx")


def test_nested_zip_member_rejected() -> None:
    inner = _zip({"word/document.xml": _docx_xml("inner")})
    data = _zip({"word/document.xml": _docx_xml("hi"), "word/media/inner.zip": inner})
    with pytest.raises(ValidationError):
        engine.extract_text(data, "bomb.docx")


def test_capped_post_read_rejects_oversize_member() -> None:
    class _Big:
        @staticmethod
        def read(name: str) -> bytes:
            return b"x" * (20 * 1024 * 1024 + 1)

    with pytest.raises(ValidationError):
        engine._read_capped(_Big(), "word/document.xml")  # type: ignore[arg-type]


# --- XXE / entity constructs -> ValidationError ---


def test_xxe_in_document_xml_rejected() -> None:
    with pytest.raises(ValidationError):
        engine.extract_text(_zip({"word/document.xml": _XXE_DOC}), "evil.docx")


def test_entity_in_shared_strings_rejected() -> None:
    evil_shared = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE sst [<!ENTITY xxe "pwned">]>'
        f'<sst xmlns="{SS_NS}"><si><t>&xxe;</t></si></sst>'
    ).encode()
    with pytest.raises(ValidationError):
        engine.extract_text(_xlsx_bytes(evil_shared, _LEGIT_SHEET), "evil.xlsx")


def test_entity_in_sheet_rejected() -> None:
    evil_sheet = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE worksheet [<!ENTITY xxe "pwned">]>'
        f'<worksheet xmlns="{SS_NS}"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>&xxe;</t></is></c></row>'
        "</sheetData></worksheet>"
    ).encode()
    with pytest.raises(ValidationError):
        engine.extract_text(_xlsx_bytes(_LEGIT_SHARED, evil_sheet), "evil.xlsx")


# --- HTTP boundary: bomb upload surfaces as 422 ---


@pytest.fixture()
def _storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(get_settings(), "max_upload_mb", 25)


def test_bomb_upload_returns_422(client: TestClient, provider_factory, _storage) -> None:
    provider_factory("Mock")
    inner = _zip({"word/document.xml": _docx_xml("inner")})
    outer = _zip({"word/document.xml": _docx_xml("hi"), "inner.zip": inner})
    r = client.post(
        "/api/v1/chat/attachments",
        files={"file": (
            "bomb.docx",
            outer,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )},
    )
    assert r.status_code == 422, r.text
    assert "nested" in r.text.lower()
