"""KB ingestion engine (V2 Phase 4, 4.2/4.3): validate → extract → normalize.

Pipeline per document: file validation (empty/size/magic) + type detection
(reuses the attachment engine — one implementation, no duplicate sniffing)
→ source metadata (filename/mime/size/sha256) → native-text extraction for
native kinds → OCR routing (text-sufficiency check; local PaddleOCR service
(PP-OCRv5 mobile bundle ``pp-ocrv5-mobile``), independently configured via
``OCR_*`` env — never ``EMBD_*``) →
extraction validation → normalization → structured preservation.

Fail-closed contract: empty or corrupt content NEVER flows to chunking or
indexing. :func:`ingest_document` returns an ``IngestResult`` with
``status="failed"`` and a reason instead of raising for content problems, so
batch callers get partial-failure semantics; :func:`require_indexable`
raises for pipeline callers that must not proceed.

Idempotency: :class:`IdempotentJobStore` dedupes on ``idempotency_key`` and
on ``(kb_id, content_hash)`` duplicate detection (ERD §7
``UNIQUE(kb_id, content_hash)``). In-process only: durable
``kb_ingest_jobs`` rows (``tollms.models.kb.KbIngestJob``) are owned by the
API ingest worker; this store mirrors that contract for engine-level
callers and tests, and its state does not survive a restart.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any

from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.services.gateway import attachments as attachment_engine
from tollms.services.ocr.routing import route_input

logger = logging.getLogger(__name__)

# MIME allowlist (ERD §7: ``mime`` allowlist-validated in service).
ALLOWED_MIME: frozenset[str] = frozenset({
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/plain", "text/csv", "text/markdown",
    "application/json",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "image/png", "image/jpeg", "image/gif", "image/webp",
})

# Extensions that carry natively extractable text (no OCR needed when
# text-sufficient). Images always route through the sufficiency check.
NATIVE_EXTS = frozenset({"pdf", "docx", "txt", "csv", "xlsx", "pptx", "json", "md"})

def max_doc_chars() -> int:
    """Operator cap for extracted text per document (boot-validated)."""
    return get_settings().kb_max_doc_chars


def __getattr__(name: str) -> object:
    # PEP 562 lazy alias: ``ing.MAX_CHARS`` reads boot-validated settings
    # without constructing Settings at import time.
    if name == "MAX_CHARS":
        return max_doc_chars()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def max_doc_bytes() -> int:
    """Operator cap for one KB source file (boot-validated)."""
    return get_settings().kb_max_doc_bytes


def detect_file_type(filename: str) -> str:
    """Kind for one upload: ``document`` | ``image`` | ``unsupported``."""
    try:
        kind = attachment_engine.detect_kind(filename)
    except Exception:
        return "unsupported"
    return kind if kind in ("document", "image") else "unsupported"


@dataclass(frozen=True)
class SourceMetadata:
    filename: str
    mime: str
    size_bytes: int
    content_hash: str  # sha256 hex (ERD §7 duplicate detection)
    file_type: str  # document | image


def validate_file(
    filename: str, content_type: str | None, data: bytes,
) -> SourceMetadata:
    """Validate one upload; raise :class:`ValidationError` on any problem."""
    name = (filename or "").strip()
    if not name:
        raise ValidationError("filename is required")
    if not data:
        raise ValidationError(f"{name}: attachment is empty")
    if len(data) > max_doc_bytes():
        raise ValidationError(
            f"{name}: exceeds {max_doc_bytes() // (1024 * 1024)} MB limit")
    mime = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in ALLOWED_MIME:
        raise ValidationError(f"{name}: unsupported content type {mime!r}")
    if not attachment_engine.sniff_ok(name, data[:16]):
        raise ValidationError(f"{name}: content does not match its extension")
    file_type = detect_file_type(name)
    if file_type == "unsupported":
        raise ValidationError(f"{name}: unsupported file type")
    return SourceMetadata(
        filename=attachment_engine.safe_name(name), mime=mime,
        size_bytes=len(data), content_hash=hashlib.sha256(data).hexdigest(),
        file_type=file_type,
    )


_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RE = re.compile(r"[ \t\u00a0]+")
_BLANK_RE = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """NFKC + control-char strip + whitespace collapse (idempotent)."""
    out = unicodedata.normalize("NFKC", text or "")
    out = _CTRL_RE.sub("", out)
    out = _WS_RE.sub(" ", out)
    out = _BLANK_RE.sub("\n\n", out.strip())
    return out


@dataclass
class IngestResult:
    """One document through the pipeline. ``failed`` never flows downstream."""

    status: str  # "ready" | "failed"
    source: SourceMetadata
    text: str = ""
    pages: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    headings: list[dict[str, Any]] = field(default_factory=list)
    method: str = ""  # "native-text" | "ocr"
    model: str = ""  # extractor model id (provenance)
    error: str = ""
    error_code: str = ""
    # Non-empty means PARTIAL: some provider rows referenced unknown pages
    # and were dropped rather than misattributed (never silently reassigned).
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status, "text": self.text, "pages": self.pages,
            "tables": self.tables, "headings": self.headings,
            "method": self.method, "model": self.model,
            "filename": self.source.filename, "mime": self.source.mime,
            "size_bytes": self.source.size_bytes,
            "content_hash": self.source.content_hash,
            "error": self.error, "error_code": self.error_code,
            "warnings": list(self.warnings),
        }


def extraction_input(
    *, doc_id: str, data: bytes, source: SourceMetadata, native_text: str | None,
) -> dict[str, Any]:
    """Build the OCR-service wire input for one validated upload
    (matches ``ocr`` POST /v1/extract ``ExtractDocIn``)."""
    import base64

    images = [base64.b64encode(data).decode()] \
        if source.file_type == "image" else []
    return {
        "doc_id": doc_id, "images_b64": images, "mime_type": source.mime,
        "native_text": native_text, "content_hash": source.content_hash,
    }


def _pdf_page_texts(data: bytes) -> list[str] | None:
    """Per-page native text via pypdf. ``None`` when the PDF cannot be
    opened at all (encrypted/corrupt) — callers fail closed."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        logger.warning("per-page PDF extraction failed: %s", exc)
        return None


def _assign_ocr_text(
    ocr_text: str | None, ocr_pages: Any, wanted: list[int],
) -> dict[int, tuple[str, Any]]:
    """Map requested 1-based pages to ``(text, confidence)``.

    Trusts result ORDER, not the service's ``page_no`` labels: result page
    ``j`` belongs to ``wanted[j]`` (images are sent in ``wanted`` order).
    Falls back to an even word-boundary split when the per-page breakdown
    is missing/mismatched — order preserved, never duplicated.
    """
    seq = [((pg.get("text") or ""), pg.get("confidence"))
           for pg in (ocr_pages or []) if isinstance(pg, dict)]
    if seq and len(seq) == len(wanted):
        return {pno: seq[j] for j, pno in enumerate(wanted)}
    text = ocr_text or ""
    if len(wanted) == 1:
        return {wanted[0]: (text, None)}
    words = text.split()
    chunk = max(1, (len(words) + len(wanted) - 1) // len(wanted))
    return {pno: (" ".join(words[j * chunk:(j + 1) * chunk]), None)
            for j, pno in enumerate(wanted)}


def _finalize(
    source: SourceMetadata, *, text: str, pages: list[dict[str, Any]],
    tables: list[dict[str, Any]], headings: list[dict[str, Any]],
    method: str, adapter: str, model: str,
    warnings: list[str] | None = None,
    enforce_sufficiency: bool = True,
) -> IngestResult:
    """Truncate + extraction validation + result build (fail-closed)."""
    cap = max_doc_chars()
    if len(text) > cap:
        text = text[:cap]  # ponytail: hard cap, paginate docs if it matters
    # Extraction validation: never silently index empty/corrupt content.
    if enforce_sufficiency:
        from tollms.services.ocr.routing import text_sufficiency

        check = text_sufficiency(text)
        if not check.sufficient:
            return IngestResult(
                status="failed", source=source, method=method, model=model,
                error=f"extracted text unusable: {check.reason}",
                error_code="VALIDATION_ERROR")
    elif not text.strip():
        return IngestResult(
            status="failed", source=source, method=method, model=model,
            error="document has no extractable text (empty or unsupported content)",
            error_code="VALIDATION_ERROR")
    return IngestResult(
        status="ready", source=source, text=text, pages=pages,
        tables=tables, headings=headings, method=method,
        model=f"{adapter}:{model}", warnings=list(warnings or []))


async def _ingest_pdf(
    *, data: bytes, source: SourceMetadata, doc_id: str,
    extraction_service: Any | None, force_ocr: bool,
) -> IngestResult:
    """Per-page native-vs-OCR routing for PDFs.

    Pages with sufficient native text stay native; image-only/insufficient
    pages are rasterized and sent to OCR in one call (images ordered by
    page). The merge preserves page order with per-page ``method``
    provenance; each page comes from exactly one source (native XOR ocr).
    """
    from tollms.services.kb import raster as raster_engine
    from tollms.services.ocr.routing import text_sufficiency

    page_texts = _pdf_page_texts(data)
    if page_texts is None:
        return IngestResult(
            status="failed", source=source, method="ocr",
            error="could not extract text from PDF (corrupt or encrypted?)",
            error_code="VALIDATION_ERROR")
    if not page_texts:
        return IngestResult(
            status="failed", source=source, method="ocr",
            error="PDF has no pages", error_code="VALIDATION_ERROR")

    native_ok = ([False] * len(page_texts) if force_ocr
                 else [text_sufficiency(t).sufficient for t in page_texts])
    if all(native_ok):
        return _finalize(
            source, text=normalize_text("\n\n".join(page_texts)),
            pages=[{"page_no": i + 1, "text": normalize_text(t),
                    "confidence": 1.0, "method": "native-text"}
                   for i, t in enumerate(page_texts)],
            tables=[], headings=[], method="native-text",
            adapter="native-text", model="native-text")

    cap = raster_engine.raster_max_pages()
    if len(page_texts) > cap:
        return IngestResult(
            status="failed", source=source, method="ocr",
            error=f"{len(page_texts)} pages exceeds max {cap}",
            error_code="VALIDATION_ERROR")
    if extraction_service is None:
        return IngestResult(
            status="failed", source=source, method="ocr",
            error="OCR required (insufficient native text) but no "
                  "extraction service is configured",
            error_code="MODEL_UNAVAILABLE")

    ocr_wanted = [i + 1 for i, ok in enumerate(native_ok) if not ok]
    renders = raster_engine.render_pdf_pages(data, pages=ocr_wanted)
    good = [r for r in renders if r.ok]
    render_err = {r.page_no: r.error for r in renders if not r.ok}
    assigned: dict[int, tuple[str, Any]] = {}
    adapter, model, tables, headings = "ocr", "ocr", [], []
    if good:
        import base64

        images = [base64.b64encode(r.png).decode() for r in good]
        items = (await extraction_service.extract(
            [{"doc_id": doc_id, "images_b64": images, "mime_type": "image/png",
              "native_text": None, "content_hash": source.content_hash}],
            idempotency_key=f"kb-ingest:{source.content_hash}",
        ))["results"]
        item = items[0]
        if item["status"] != "ok" or item["result"] is None:
            return IngestResult(
                status="failed", source=source, method="ocr",
                error=item.get("error") or "extraction failed",
                error_code=item.get("error_code") or "PROVIDER_ERROR")
        res = item["result"]
        adapter, model = res.get("adapter", "") or "ocr", res.get("model", "") or "ocr"
        wanted = [r.page_no for r in good]
        assigned = _assign_ocr_text(res.get("text"), res.get("pages"), wanted)

        def _orig(seq: Any) -> Any | None:
            # M1: unknown page labels map to None (dropped + warned below),
            # never to wanted[-1] — silently attributing a provider row to
            # the wrong page corrupts citations.
            try:
                j = int(seq) - 1  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return None
            if 0 <= j < len(wanted):
                return wanted[j]
            return None

        dropped = 0
        tables = []
        for t in res.get("tables") or []:
            pno = _orig(t.get("page_no"))
            if pno is None:
                dropped += 1
                continue
            tables.append({"page_no": pno, "rows": t.get("rows"),
                           "caption": t.get("caption", "")})
        headings = []
        for b in res.get("headings") or []:
            pno = _orig(b.get("page_no"))
            if pno is None:
                dropped += 1
                continue
            headings.append({"text": b.get("text"), "page_no": pno,
                             "level": b.get("level", 0)})
        part_warnings = (
            [f"partial: dropped {dropped} table/heading rows with unknown "
             "page_no (not attributed to any page)"] if dropped else [])

    texts: list[str] = []
    merged: list[dict[str, Any]] = []
    used_native = used_ocr = False
    for i, native_text in enumerate(page_texts):
        page_no = i + 1
        if native_ok[i]:
            entry = {"page_no": page_no, "text": normalize_text(native_text),
                     "confidence": 1.0, "method": "native-text"}
            used_native = True
        elif page_no in assigned and assigned[page_no][0].strip():
            otext, conf = assigned[page_no]
            entry = {"page_no": page_no, "text": normalize_text(otext),
                     "confidence": conf, "method": "ocr"}
            used_ocr = True
        else:
            entry = {"page_no": page_no, "text": "", "confidence": None,
                     "method": "ocr",
                     "error": render_err.get(
                         page_no, "ocr returned no text for this page")}
        merged.append(entry)
        if entry["text"].strip():
            texts.append(entry["text"])
    method = ("mixed" if used_native and used_ocr
              else "native-text" if used_native else "ocr")
    return _finalize(source, text=normalize_text("\n\n".join(texts)),
                     pages=merged, tables=tables, headings=headings,
                     method=method, adapter=adapter, model=model,
                     warnings=part_warnings)


async def ingest_document(
    *,
    filename: str, content_type: str | None, data: bytes,
    doc_id: str | None = None,
    extraction_service: Any | None = None,  # OcrClient (HTTP), OCR path only
    force_ocr: bool = False,
) -> IngestResult:
    """Validate + extract + normalize one upload (never raises on content)."""
    source = validate_file(filename, content_type, data)
    doc_id = doc_id or uuid.uuid4().hex
    ext = source.filename.rsplit(".", 1)[-1].lower()

    if ext == "pdf" and source.file_type == "document":
        return await _ingest_pdf(
            data=data, source=source, doc_id=doc_id,
            extraction_service=extraction_service, force_ocr=force_ocr)

    native_text: str | None = None
    if ext in NATIVE_EXTS and source.file_type == "document" and not force_ocr:
        try:
            native_text = attachment_engine.extract_text(data, source.filename)
        except ValidationError as exc:
            logger.warning("native extraction failed for %s: %s", source.filename, exc)
            native_text = None
        return _finalize(
            source, text=normalize_text(native_text or ""), pages=[],
            tables=[], headings=[], method="native-text",
            adapter="native-text", model="native-text",
            enforce_sufficiency=False)

    method, _check = route_input(native_text if not force_ocr else "")
    text, pages, tables, headings = "", [], [], []
    model, adapter = "native-text", "native-text"
    if method == "native-text":
        text = normalize_text(native_text or "")
    else:
        if extraction_service is None:
            return IngestResult(
                status="failed", source=source, method="ocr",
                error="OCR required (insufficient native text) but no "
                      "extraction service is configured",
                error_code="MODEL_UNAVAILABLE")
        items = (await extraction_service.extract(
            [extraction_input(doc_id=doc_id, data=data, source=source,
                              native_text=native_text)],
            idempotency_key=f"kb-ingest:{source.content_hash}",
        ))["results"]
        item = items[0]
        if item["status"] != "ok" or item["result"] is None:
            return IngestResult(
                status="failed", source=source, method="ocr",
                error=item.get("error") or "extraction failed",
                error_code=item.get("error_code") or "PROVIDER_ERROR")
        res = item["result"]
        model, adapter = res.get("model", ""), res.get("adapter", "")
        text = normalize_text(res.get("text") or "")
        pages = [{"page_no": p.get("page_no"), "text": p.get("text"),
                  "confidence": p.get("confidence")}
                 for p in (res.get("pages") or [])]
        tables = [{"page_no": t.get("page_no"), "rows": t.get("rows"),
                   "caption": t.get("caption", "")}
                  for t in (res.get("tables") or [])]
        headings = [{"text": b.get("text"), "page_no": b.get("page_no"),
                     "level": b.get("level", 0)}
                    for b in (res.get("headings") or [])]

    return _finalize(source, text=text, pages=pages, tables=tables,
                     headings=headings, method=method, adapter=adapter,
                     model=model)


def require_indexable(result: IngestResult) -> IngestResult:
    """Fail closed for pipeline callers: ``failed`` results raise, never flow."""
    if result.status != "ready" or not result.text.strip():
        raise ValidationError(
            result.error or "document has no indexable text; refusing to index")
    return result


class IdempotentJobStore:
    """In-process ingest-job dedupe on ``idempotency_key`` + content hash.

    Mirrors the ``kb_ingest_jobs`` contract (``queued|running|done|failed`` +
    ``UNIQUE(kb_id, idempotency_key)`` on the durable table). The API ingest
    worker owns durable rows; this in-memory store is the engine-level
    mirror and loses state on restart.
    """

    def __init__(self) -> None:
        # ponytail: in-process memo; persistent ledger when workers land
        self._by_key: dict[str, dict[str, Any]] = {}
        self._by_content: dict[tuple[str, str], str] = {}  # (kb_id, hash) -> job id

    @staticmethod
    def normalize_key(key: str | None, content_hash: str) -> str:
        key = (key or "").strip()
        if key:
            if not re.fullmatch(r"[A-Za-z0-9:_\-.]{1,128}", key):
                raise ValidationError("invalid idempotency key")
            return key
        return f"kb-ingest:{content_hash}"

    def claim(
        self, *, kb_id: str, content_hash: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Claim a job; replays return the stored outcome (no re-execution)."""
        key = self.normalize_key(idempotency_key, content_hash)
        if key in self._by_key:
            job = self._by_key[key]
            job["replayed"] = True
            return job
        dup_of = self._by_content.get((kb_id, content_hash))
        if dup_of is not None:
            return {"job_id": dup_of, "state": "done", "duplicate": True,
                    "replayed": True, "idempotency_key": key}
        job = {"job_id": uuid.uuid4().hex, "state": "queued", "kb_id": kb_id,
               "content_hash": content_hash, "idempotency_key": key,
               "attempt": 0, "last_error": None, "replayed": False,
               "duplicate": False}
        self._by_key[key] = job
        self._by_content[(kb_id, content_hash)] = job["job_id"]
        return job

    def transition(self, key: str, state: str, *, error: str | None = None) -> dict:
        if state not in ("queued", "running", "done", "failed"):
            raise ValidationError(f"invalid job state {state!r}")
        job = self._by_key.get(key)
        if job is None:
            raise ValidationError("unknown idempotency key")
        job["state"] = state
        if state == "running":
            job["attempt"] += 1
        if error is not None:
            job["last_error"] = error[:2000]
        return job
