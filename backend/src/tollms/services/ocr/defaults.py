"""Recommended OCR default: Qwen-VL-OCR (3.9).

VERIFICATION STATUS: **UNVERIFIED** — recorded 2026-11-08 with no route to
any authoritative source. The model id below is an operator-facing default
that MUST be confirmed against the deployment's ``GET /v1/models`` before
serving traffic; capability ``supports_ocr_extraction`` defaults to
``None`` (= unknown → fail-closed) for the same reason.

Independent from embedding config: ``OCR_*`` env only, never ``EMBD_*``.

How to verify: point ``OCR_BASE_URL`` at the deployment, ``GET /v1/models``
must list ``OCR_MODEL`` with OCR/vision support, ``GET /health`` +
``GET /ready`` green; then set ``OCR_CAPABILITY_CONFIRMED=true``.
"""

from __future__ import annotations

import os

MODEL_ID = os.environ.get("OCR_MODEL", "qwen-vl-ocr")


def ocr_config() -> dict:
    return {
        "base_url": os.environ.get("OCR_BASE_URL", "http://localhost:8003"),
        "model": MODEL_ID,
        "adapter": "qwen-vl-ocr",
        # None = UNVERIFIED → fail-closed until the operator confirms.
        "supports_ocr_extraction": (
            True if os.environ.get("OCR_CAPABILITY_CONFIRMED", "").lower() == "true"
            else None
        ),
        "verified": False,
        "note": "UNVERIFIED 2026-11-08: confirm model id + capability via "
                "deployment /v1/models + health before serving.",
    }
