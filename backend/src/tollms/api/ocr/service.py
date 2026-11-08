"""OCR application service: config → extractor + engine wiring."""

from __future__ import annotations

import base64
import binascii
import os

from tollms.services.ocr.adapters import DocumentExtractor, QwenVLOCRExtractor
from tollms.services.ocr.defaults import ocr_config
from tollms.services.ocr.service import ExtractInput, ExtractionService
from tollms.services.ocr.types import ExtractionPageLimitError


def build_extractor(config: dict | None = None,
                    transport=None) -> tuple[DocumentExtractor, dict]:
    """Extractor from operator config (``OCR_*`` env, independent of EMBD_*)."""
    cfg = config or ocr_config()
    extractor = QwenVLOCRExtractor(
        base_url=cfg["base_url"], model=cfg["model"],
        api_key=os.environ.get("OCR_API_KEY"), transport=transport)
    return extractor, cfg


def build_engine(extractor: DocumentExtractor, config: dict,
                 max_pages: int | None = None) -> ExtractionService:
    return ExtractionService(
        extractor, config["model"],
        supports_ocr_extraction=config.get("supports_ocr_extraction"),
        max_pages=max_pages or int(os.environ.get("OCR_MAX_PAGES", "50")))


def to_extract_input(doc) -> tuple[ExtractInput, str]:
    """Decode one request document. Bad base64 is a per-item failure, not a 422."""
    images: list[bytes] = []
    decode_error = ""
    for chunk in doc.images_b64:
        try:
            images.append(base64.b64decode(chunk, validate=True))
        except (binascii.Error, ValueError):
            decode_error = "invalid base64 in images_b64"
            break
    return ExtractInput(
        doc_id=doc.doc_id, images=[] if decode_error else images,
        mime_type=doc.mime_type, native_text=doc.native_text,
        content_hash=doc.content_hash, force_ocr=doc.force_ocr,
    ), decode_error


def check_batch_size(n: int) -> None:
    if n > 10:
        raise ExtractionPageLimitError(f"batch of {n} exceeds max 10")
