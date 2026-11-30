"""OCR service defaults: local PaddleOCR (PP-OCRv5 mobile line).

Default adapter is the in-process PaddleOCR extractor (``paddleocr-local``,
``OCR_ADAPTER_KIND=local``): PP-OCRv5 mobile det+rec on CPU, models cached in
``OCR_MODEL_CACHE`` (``/models`` in compose). No external calls on the local
path. The legacy third-party Qwen-VL-OCR adapter stays available via
``OCR_ADAPTER_KIND=qwen-vl-ocr`` with explicit operator config.

Capability stays fail-closed: ``supports_ocr_extraction`` is True only when
the operator sets ``OCR_CAPABILITY_CONFIRMED=true``; readiness additionally
requires a successful local warmup (see router ``/ready``).
"""

from __future__ import annotations

import os

from ocr.engine.adapters import PINNED_LOCAL_MODEL

MODEL_ID = os.environ.get("OCR_MODEL", "").strip() or PINNED_LOCAL_MODEL


def ocr_config() -> dict:
    kind = os.environ.get("OCR_ADAPTER_KIND", "local").strip().lower()
    confirmed = os.environ.get("OCR_CAPABILITY_CONFIRMED", "").lower() == "true"
    if kind == "local":
        return {
            "base_url": "local",
            "model": MODEL_ID,
            "adapter": "paddleocr-local",
            "adapter_kind": "local",
            # None = UNCONFIRMED → fail-closed until the operator confirms.
            "supports_ocr_extraction": True if confirmed else None,
            "verified": False,
            "note": "local PaddleOCR PP-OCRv5 mobile det+rec; "
                    "set OCR_CAPABILITY_CONFIRMED=true after /ready is green.",
        }
    return {
        "base_url": os.environ.get("OCR_BASE_URL", "http://localhost:8003"),
        "model": MODEL_ID,
        "adapter": "qwen-vl-ocr",
        "adapter_kind": "qwen-vl-ocr",
        # None = UNVERIFIED → fail-closed until the operator confirms.
        "supports_ocr_extraction": True if confirmed else None,
        "verified": False,
        "note": "UNVERIFIED third-party adapter: confirm model id + capability "
                "via deployment /v1/models + health before serving.",
    }
