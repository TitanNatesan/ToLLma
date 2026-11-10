"""OCR application service: config → extractor + engine wiring."""

from __future__ import annotations

import base64
import binascii
import os

from ocr.core.exceptions import ValidationError
from ocr.engine.adapters import (
    LOCAL_ADAPTER_NAME,
    DocumentExtractor,
    PaddleOCRExtractor,
    QwenVLOCRExtractor,
)
from ocr.engine.defaults import ocr_config
from ocr.engine.service import ExtractInput, ExtractionService
from ocr.engine.types import ExtractionPageLimitError


def build_extractor(config: dict | None = None,
                    transport=None) -> tuple[DocumentExtractor, dict]:
    """Extractor from operator config (``OCR_*`` env, independent of EMBD_*).

    Local PaddleOCR is the default (``adapter: paddleocr-local``); explicit
    third-party adapter names (e.g. ``qwen-vl-ocr``) keep the legacy remote
    wiring. The local extractor constructs lazily — no disk/network here.
    """
    cfg = config or ocr_config()
    adapter = cfg.get("adapter", LOCAL_ADAPTER_NAME)
    kind = cfg.get("adapter_kind") or os.environ.get("OCR_ADAPTER_KIND", "local")
    if kind == "local" and adapter == LOCAL_ADAPTER_NAME:
        extractor = PaddleOCRExtractor(
            model=cfg["model"],
            model_cache_dir=os.environ.get("OCR_MODEL_CACHE", ""))
        return extractor, cfg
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


# Pre-decode request-byte guard: a batch holds <=10 docs and the backend
# caps uploads at 20MB/doc, so legit b64 traffic stays under
# 10 x 20MB x 4/3 inflation + headroom. Reject above it BEFORE any
# base64.b64decode runs (decode-everything-first = OOM/worker-hold).
MAX_EXTRACT_B64_CHARS = 320_000_000


def check_batch_bytes(documents) -> None:
    total = sum(len(chunk) for doc in documents for chunk in doc.images_b64)
    if total > MAX_EXTRACT_B64_CHARS:
        raise ValidationError(
            f"extract batch too large: {total} chars > {MAX_EXTRACT_B64_CHARS}")
