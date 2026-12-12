"""Extraction service: native-text vs OCR routing + bounded batch extraction.

Routing (3.10): ``route_input`` runs the text-sufficiency check — documents
with enough native text skip OCR entirely. Batch ``extract_documents`` is
bounded (page + batch caps), per-item partial failures (one bad document
never fails the batch), and idempotent on ``(idempotency_key, content_hash)``.

``MIN_NATIVE_CHARS``/``MIN_ALPHA_RATIO`` mirror by value the backend
canonical ``backend/src/tollms/services/ocr/routing.py`` (pinned by
``ocr/tests/test_sufficiency_parity.py``, IF-04; no shared package).
"""

from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from ocr.engine.adapters import DocumentExtractor, validate_ocr_capability
from ocr.engine.types import (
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
# Idempotency replay cache: bounded LRU (no unbounded process growth) with
# a 24h entry TTL (stale content-hashes never replay forever).
IDEM_CACHE_MAX = 1000
IDEM_CACHE_TTL_S = 24 * 3600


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
        # (key -> (stored_at_epoch_s, item)); LRU-capped + TTL'd below.
        self._idem_store: OrderedDict[str, tuple[float, BatchItemResult]] = (
            OrderedDict()
        )

    def _idem_get(self, key: str) -> BatchItemResult | None:
        """Fresh cached item (LRU touch), or None when absent/stale."""
        import time as _time

        hit = self._idem_store.get(key)
        if hit is None:
            return None
        stored_at, item = hit
        if _time.time() - stored_at > IDEM_CACHE_TTL_S:
            try:
                del self._idem_store[key]
            except KeyError:
                pass
            return None
        self._idem_store.move_to_end(key)
        return item

    def _idem_put(self, key: str, item: BatchItemResult) -> None:
        """Store a replay; evict oldest past the cap (bounded memory)."""
        import time as _time

        self._idem_store[key] = (_time.time(), item)
        self._idem_store.move_to_end(key)
        while len(self._idem_store) > IDEM_CACHE_MAX:
            self._idem_store.popitem(last=False)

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
            if key:
                cached = self._idem_get(key)
                if cached is not None:  # idempotent replay
                    results.append(cached)
                    continue
            item = await self._extract_one(doc)
            if key and item.status == "ok":
                self._idem_put(key, item)
            results.append(item)
        return results

    async def _extract_one(self, doc: ExtractInput) -> BatchItemResult:
        from ocr.engine import adapters as _a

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
                                   error=str(exc)[:500],
                                   error_code=getattr(code, "value", str(code)))

    def _native_page(self, doc: ExtractInput):
        from ocr.engine.types import OCRBlock, OCRPage

        text = (doc.native_text or "").strip()
        para = OCRBlock(kind="paragraph", text=text, page_no=1, confidence=1.0)
        return OCRPage(page_no=1, text=text, blocks=[para], confidence=1.0)
