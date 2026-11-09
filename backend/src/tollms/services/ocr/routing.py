"""OCR routing policy (backend copy, by value).

The OCR engine lives in the separate ``ocr`` service. The ingestion path
needs only the text-sufficiency gate to decide native-text vs OCR; the
thresholds below mirror the service contract. If they diverge, routing
still fails safe (worst case: an extra OCR call or a natively-extractable
doc routed to OCR, never silent loss).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

OcrMethod = Literal["native-text", "ocr"]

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
    """Routing decision: 'native-text' when sufficient, else 'ocr'."""
    check = text_sufficiency(native_text)
    return ("native-text" if check.sufficient else "ocr", check)
