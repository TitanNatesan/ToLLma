"""Extraction service: native-text vs OCR routing + bounded batch extraction.

Routing (3.10): ``route_input`` runs the text-sufficiency check — documents
with enough native text skip OCR entirely. Batch ``extract_documents`` is
bounded (page + batch caps), per-item partial failures (one bad document
never fails the batch), and idempotent on ``(idempotency_key, content_hash)``.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from tollms.services.ocr.adapters import DocumentExtractor, validate_ocr_capability
from tollms.services.ocr.types import (
    BatchItemResult,
    ExtractionPageLimitError,
    ExtractionResult,
    OcrMethod,
)

logger = logging.getLogger(__name__)

MAX_PAGES = 50
MAX_BATCH = 10
MIN_NATIVE_CHARS = 200
MIN_ALPHA_RATIO = 0.30


@dataclass(frozen=True)
class TextSufficiency:
    sufficient: bool
    chars: int
    alpha_ratio: float
    reason: str


def text_sufficiency(text: str | None) -> TextSufficiency:
    """Native-text sufficiency check: length + alphabetic density."""
    text = text or ""
    chars = len(text.strip())
    alpha = sum(1 for c in text if c.isalpha())
    ratio = (alpha / len(text)) if text else 0.0
    if chars < MIN_NATIVE_CHARS:
        return TextSufficiency(False, chars, ratio,
                               f"only {chars} chars (< {MIN_NATIVE_CHARS})")
    if ratio < MIN_ALPHA_RATIO:
        return TextSufficiency(False, chars, ratio,
                               f"alpha ratio {ratio:.2f} (< {MIN_ALPHA_RATIO:.2f})")
    return TextSufficiency(True, chars, ratio, "native text sufficient")


def route_input(native_text: str | None) -> tuple[OcrMethod, TextSufficiency]:
    """Routing decision helper: 'native-text' when sufficient, else 'ocr'."""
    check = text_sufficiency(native_text)
    return ("native-text" if check.sufficient else "ocr", check)


@dataclass
class ExtractInput:
    doc_id: str
    images: list[bytes] = field(default_factory=list)
    mime_type: str = "image/png"
    native_text: str | None = None
    content_hash: str = ""
    force_ocr: bool = False

    def resolved_hash(self) -> str:
        if self.content_hash:
            return self.content_hash
        h = hashlib.sha256()
        if self.native_text:
            h.update(self.native_text.encode())
        for img in self.images:
            h.update(img)
        return h.hexdigest()


class ExtractionService:
    """Orchestrates routing + extraction. Extractor + OCR model injected."""

    def __init__(self, extractor: DocumentExtractor, model: str,
                 supports_ocr_extraction: bool | None = None,
                 max_pages: int = MAX_PAGES, max_batch: int = MAX_BATCH) -> None:
        self._extractor = extractor
        self._model = model
        self._capability = supports_ocr_extraction
        self._max_pages = max_pages
        self._max_batch = max_batch
        # ponytail: in-process memo; persistent ledger when workers land
        self._idem_store: dict[str, BatchItemResult] = {}

    def _idem_key(self, key: str | None, doc: ExtractInput) -> str | None:
        return f"{key}:{doc.doc_id}:{doc.resolved_hash()}" if key else None

    async def extract_documents(
        self, docs: list[ExtractInput], *, idempotency_key: str | None = None,
    ) -> list[BatchItemResult]:
        if len(docs) > self._max_batch:
            raise ExtractionPageLimitError(
                f"batch of {len(docs)} exceeds max {self._max_batch}")
        results: list[BatchItemResult] = []
        for doc in docs:
            key = self._idem_key(idempotency_key, doc)
            if key and key in self._idem_store:  # idempotent replay
                results.append(self._idem_store[key])
                continue
            item = await self._extract_one(doc)
            if key and item.status == "ok":
                self._idem_store[key] = item
            results.append(item)
        return results

    async def _extract_one(self, doc: ExtractInput) -> BatchItemResult:
        from tollms.services.ocr import adapters as _a

        method, _ = route_input(doc.native_text)
        if method == "native-text" and not doc.force_ocr:
            result = _a._assemble(
                [self._native_page(doc)], model="native-text", adapter="native-text",
                method="native-text", metadata={"doc_id": doc.doc_id})
            return BatchItemResult(doc_id=doc.doc_id, status="ok", result=result)
        try:
            validate_ocr_capability(self._capability, self._model)
        except Exception as exc:
            return BatchItemResult(doc_id=doc.doc_id, status="failed",
                                   error=str(exc), error_code="MODEL_NOT_CAPABLE")
        if len(doc.images) > self._max_pages:
            return BatchItemResult(
                doc_id=doc.doc_id, status="failed",
                error=f"{len(doc.images)} pages exceeds max {self._max_pages}",
                error_code="VALIDATION_ERROR")
        if not doc.images:
            return BatchItemResult(doc_id=doc.doc_id, status="failed",
                                   error="no page images and no sufficient native text",
                                   error_code="VALIDATION_ERROR")
        try:
            self._extractor.require_ocr()
            result = await self._extractor.extract(
                doc.images[: self._max_pages], model=self._model,
                mime_type=doc.mime_type)
            return BatchItemResult(doc_id=doc.doc_id, status="ok", result=result)
        except Exception as exc:
            logger.warning("extraction failed for %s: %s", doc.doc_id, exc)
            code = getattr(exc, "code", "PROVIDER_ERROR")
            return BatchItemResult(doc_id=doc.doc_id, status="failed",
                                   error=str(exc)[:500], error_code=str(code))

    def _native_page(self, doc: ExtractInput):
        from tollms.services.ocr.types import OCRBlock, OCRPage

        text = (doc.native_text or "").strip()
        para = OCRBlock(kind="paragraph", text=text, page_no=1, confidence=1.0)
        return OCRPage(page_no=1, text=text, blocks=[para], confidence=1.0)
