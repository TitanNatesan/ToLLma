"""Reusable document-extraction engine (provider-agnostic normalized schema)."""

from tollms.services.ocr.types import (  # noqa: F401
    BatchItemResult,
    BBox,
    ExtractionError,
    ExtractionNotCapableError,
    ExtractionPageLimitError,
    ExtractionProvenance,
    ExtractionResult,
    ExtractionUnavailableError,
    OCRBlock,
    OCRPage,
    OCRTable,
    OcrMethod,
)
from tollms.services.ocr.adapters import (  # noqa: F401
    DocumentExtractor,
    ExtractorHealth,
    ExtractorMetadata,
    QwenVLOCRExtractor,
    validate_ocr_capability,
)
from tollms.services.ocr.service import (  # noqa: F401
    ExtractInput,
    ExtractionService,
    TextSufficiency,
    route_input,
    text_sufficiency,
)
