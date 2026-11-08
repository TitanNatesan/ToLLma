"""Document-extraction normalized schema + error taxonomy (3.8–3.10).

Every extractor returns :class:`ExtractionResult` — text, per-page blocks in
reading order, headings/paragraphs/tables, bounding boxes, confidence, and
full method/model provenance. Never raw provider payloads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from tollms.core.exceptions import ErrorCode, ValidationError

OcrMethod = Literal["native-text", "ocr"]


class ExtractionError(ValidationError):
    code = ErrorCode.PROVIDER_ERROR
    status_code = 502


class ExtractionNotCapableError(ValidationError):
    """Model lacks OCR extraction capability. 422, never silently downgraded."""

    code = ErrorCode.MODEL_NOT_CAPABLE


class ExtractionPageLimitError(ValidationError):
    """Document exceeds the page cap. 422 with the cap in the message."""

    code = ErrorCode.VALIDATION_ERROR


class ExtractionUnavailableError(ExtractionError):
    code = ErrorCode.MODEL_UNAVAILABLE
    status_code = 503


@dataclass(frozen=True)
class BBox:
    """Normalized 0–1 coordinates on the page: [x0, y0, x1, y1]."""

    x0: float
    y0: float
    x1: float
    y1: float

    def to_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]


@dataclass(frozen=True)
class OCRBlock:
    kind: str  # "heading" | "paragraph" | "table" | "figure" | "line"
    text: str
    page_no: int
    bbox: BBox | None = None
    confidence: float | None = None
    level: int = 0  # heading depth; 0 for non-headings


@dataclass(frozen=True)
class OCRTable:
    page_no: int
    rows: list[list[str]]
    bbox: BBox | None = None
    confidence: float | None = None
    caption: str = ""


@dataclass(frozen=True)
class OCRPage:
    page_no: int
    text: str
    blocks: list[OCRBlock] = field(default_factory=list)
    tables: list[OCRTable] = field(default_factory=list)
    width: int | None = None
    height: int | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class ExtractionProvenance:
    method: OcrMethod
    model: str  # registry/provider model id that performed extraction
    adapter: str  # adapter name (e.g. "qwen-vl-ocr")
    page_count: int
    truncated: bool = False


@dataclass(frozen=True)
class ExtractionResult:
    """Normalized extraction. ``text`` is pages joined in reading order."""

    text: str
    pages: list[OCRPage]
    reading_order: list[int]  # page_no sequence the text follows
    headings: list[OCRBlock]
    paragraphs: list[OCRBlock]
    tables: list[OCRTable]
    confidence: float | None
    metadata: dict[str, Any]
    provenance: ExtractionProvenance

    def to_dict(self) -> dict[str, Any]:
        def block(b: OCRBlock) -> dict[str, Any]:
            return {"kind": b.kind, "text": b.text, "page_no": b.page_no,
                    "bbox": b.bbox.to_list() if b.bbox else None,
                    "confidence": b.confidence, "level": b.level}

        def table(t: OCRTable) -> dict[str, Any]:
            return {"page_no": t.page_no, "rows": t.rows,
                    "bbox": t.bbox.to_list() if t.bbox else None,
                    "confidence": t.confidence, "caption": t.caption}

        return {
            "text": self.text,
            "pages": [{"page_no": p.page_no, "text": p.text,
                       "blocks": [block(b) for b in p.blocks],
                       "tables": [table(t) for t in p.tables],
                       "width": p.width, "height": p.height,
                       "confidence": p.confidence} for p in self.pages],
            "reading_order": list(self.reading_order),
            "headings": [block(b) for b in self.headings],
            "paragraphs": [block(b) for b in self.paragraphs],
            "tables": [table(t) for t in self.tables],
            "confidence": self.confidence,
            "metadata": dict(self.metadata),
            "method": self.provenance.method,
            "model": self.provenance.model,
            "adapter": self.provenance.adapter,
            "page_count": self.provenance.page_count,
            "truncated": self.provenance.truncated,
        }


@dataclass(frozen=True)
class BatchItemResult:
    """One document of a batch: ok carries the result, failed carries why."""

    doc_id: str
    status: str  # "ok" | "failed" | "skipped"
    result: ExtractionResult | None = None
    error: str = ""
    error_code: str = ""
