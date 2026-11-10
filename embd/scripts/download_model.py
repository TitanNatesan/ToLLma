#!/usr/bin/env python3
"""Pre-pull embedding weights into the persistent cache (idempotent).

Skips the download when the marker + pinned-revision weights already exist.
Defaults to the configured model (``EMBD_MODEL_ID``/``EMBD_MODEL_REVISION``,
i.e. BAAI/bge-small-en-v1.5 ~127MB unless overridden)::

    PYTHONPATH=src python3 scripts/download_model.py [--model-id ...] [--revision ...]

Writes a per-model ``.embd-<org>_<repo>@<rev>.ready`` marker on success; the
service never presents a partial cache as ready.
"""

from __future__ import annotations

import argparse
import json
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-id", default=None)
    parser.add_argument("--revision", default=None)
    parser.add_argument("--cache-dir", default=None)
    args = parser.parse_args()

    from embd.engine import downloader
    from embd.engine.catalog import DEFAULT_MODEL_ID, DEFAULT_REVISION, get_spec
    from embd.engine.config import load_config

    if args.model_id or args.revision or args.cache_dir:
        model_id = args.model_id or DEFAULT_MODEL_ID
        spec = get_spec(model_id)
        revision = args.revision or (spec.revision if spec else DEFAULT_REVISION)
        import os
        cache = args.cache_dir or os.environ.get("EMBD_MODEL_CACHE", "/models")
        token = os.environ.get("HF_TOKEN", "").strip() or None
    else:
        config = load_config()
        model_id, revision, cache, token = (
            config.model_id, config.revision, config.cache_dir, config.hf_token)
    try:
        info = downloader.ensure_model_cached(model_id, revision, cache, token)
    except Exception as exc:  # fail-closed: no marker, non-zero exit
        print(f"download FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"model_id": model_id, "revision": revision,
                      "cache_dir": cache, **info}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
