"""Explicit pre-pull: download pinned PaddleOCR models into OCR_MODEL_CACHE.

Skips re-download when the cache is warm. Never runs at Docker build time;
run it (or just start the service — first-run warmup downloads too) before
serving traffic::

    PYTHONPATH=src OCR_MODEL_CACHE=/models python scripts/prepull_models.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ocr.engine.adapters import (  # noqa: E402
    PINNED_BUNDLES,
    PINNED_LOCAL_MODEL,
    PaddleOCRExtractor,
    _warmup_fixture_png,
)


def main() -> int:
    cache = os.environ.get("OCR_MODEL_CACHE", "")
    model = os.environ.get("OCR_MODEL", PINNED_LOCAL_MODEL)
    print(f"model={model} cache={cache or '(paddle default)'}", flush=True)
    print(f"bundle={PINNED_BUNDLES.get(model)}", flush=True)
    extractor = PaddleOCRExtractor(model=model, model_cache_dir=cache or None)
    start = time.monotonic()
    ok = extractor.warmup()
    elapsed = time.monotonic() - start
    print(f"warmed_up={ok} warmup_s={elapsed:.1f}", flush=True)
    if ok:
        fixture = _warmup_fixture_png()
        print(f"fixture_bytes={len(fixture)}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
