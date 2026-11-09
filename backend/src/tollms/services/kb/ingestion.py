"""KB ingestion engine (V2 Phase 4, 4.2/4.3): validate → extract → normalize.

Pipeline per document: file validation (empty/size/magic) + type detection
(reuses the attachment engine — one implementation, no duplicate sniffing)
→ source metadata (filename/mime/size/sha256) → native-text extraction for
native kinds → OCR routing (text-sufficiency check; Qwen-VL-OCR service from
P3, independently configured via ``OCR_*`` env — never ``EMBD_*``) →
extraction validation → normalization → structured preservation.

Fail-closed contract: empty or corrupt content NEVER flows to chunking or
indexing. :func:`ingest_document` returns an ``IngestResult`` with
``status="failed"`` and a reason instead of raising for content problems, so
batch callers get partial-failure semantics; :func:`require_indexable`
raises for pipeline callers that must not proceed.

Idempotency: :class:`IdempotentJobStore` dedupes on ``idempotency_key`` and
on ``(kb_id, content_hash)`` duplicate detection (ERD §7
``UNIQUE(kb_id, content_hash)``). In-process only — the durable
``kb_ingest_jobs`` rows land with the models scope; swap the store then.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any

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

MAX_CHARS = int(os.environ.get("KB_MAX_DOC_CHARS", "500000"))


def max_doc_bytes() -> int:
    """Operator cap for one KB source file (default 100 MiB)."""
    try:
        return int(os.environ.get("KB_MAX_DOC_BYTES", str(100 * 1024 * 1024)))
    except ValueError:
        return 100 * 1024 * 1024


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status, "text": self.text, "pages": self.pages,
            "tables": self.tables, "headings": self.headings,
            "method": self.method, "model": self.model,
            "filename": self.source.filename, "mime": self.source.mime,
            "size_bytes": self.source.size_bytes,
            "content_hash": self.source.content_hash,
            "error": self.error, "error_code": self.error_code,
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

    native_text: str | None = None
    if ext in NATIVE_EXTS and source.file_type == "document":
        try:
            native_text = attachment_engine.extract_text(data, source.filename)
        except ValidationError as exc:
            logger.warning("native extraction failed for %s: %s", source.filename, exc)
            native_text = None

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

    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]  # ponytail: hard cap, paginate docs if it matters
    # Extraction validation: never silently index empty/corrupt content.
    from tollms.services.ocr.routing import text_sufficiency

    check = text_sufficiency(text)
    if not check.sufficient:
        return IngestResult(
            status="failed", source=source, method=method, model=model,
            error=f"extracted text unusable: {check.reason}",
            error_code="VALIDATION_ERROR")
    return IngestResult(
        status="ready", source=source, text=text, pages=pages,
        tables=tables, headings=headings, method=method, model=f"{adapter}:{model}")


def require_indexable(result: IngestResult) -> IngestResult:
    """Fail closed for pipeline callers: ``failed`` results raise, never flow."""
    if result.status != "ready" or not result.text.strip():
        raise ValidationError(
            result.error or "document has no indexable text; refusing to index")
    return result


class IdempotentJobStore:
    """In-process ingest-job dedupe on ``idempotency_key`` + content hash.

    Mirrors the ``kb_ingest_jobs`` contract (``queued|running|done|failed`` +
    ``UNIQUE(idempotency_key)``); durable rows land with the models scope.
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
