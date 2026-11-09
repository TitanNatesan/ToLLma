"""Recommended platform default: Qwen3-VL-Embedding-2B (3.4).

VERIFICATION STATUS: **UNVERIFIED** — recorded 2026-11-08 on a host with no
route to any authoritative source (models.dev and Hugging Face Hub both
unreachable: DNS/connect timeouts). Per Model Catalog Source Policy, model
metadata must come from models.dev; nothing below was fetched from it.

What is KNOWN (from the Phase 3 requirement text, not a catalog):
- Registry key: ``qwen3-vl-embedding-2b`` (derived from the required name).
- Intended role: recommended platform default for text embeddings; the
  multimodal-embedding flavor stays disabled until the deployment's own
  ``/v1/models`` + health report it.

What is PLACEHOLDER (must be replaced from the deployment, never presented
as fact): ``dimensions``, ``metric``, ``encoding``. The seed below stores
``dimensions=None`` (= UNVERIFIED: refuse to serve embeds) so a dims value
can only arrive via explicit operator config (``EMBD_QWEN3_VL_DIMS`` /
``EMBD_QWEN3_VL_METRIC``) or the real registry row written by the
models/migrations owner after consulting models.dev.

How to verify (operator runbook):
1. ``GET <EMBD_URL>/v1/models`` — confirm ``qwen3-vl-embedding-2b`` present
   with concrete ``dimensions``/``metric``; copy them into the registry row.
2. ``GET <EMBD_URL>/health`` + ``GET <EMBD_URL>/ready`` — ``ready=true``.
3. Flip this module's ``VERIFIED`` flag only after (1)+(2) with the source
   noted (models.dev entry or deployment report).
"""

from __future__ import annotations

import os

MODEL_KEY = "qwen3-vl-embedding-2b"

VERIFIED = False
VERIFICATION_NOTE = (
    "UNVERIFIED 2026-11-08: no network route to models.dev or Hub; "
    "dimensions/metric/encoding are placeholders, not catalog facts."
)


def _dims_default() -> int | None:
    raw = os.environ.get("EMBD_QWEN3_VL_DIMS", "").strip()
    return int(raw) if raw.isdigit() else None


def qwen3_vl_embedding_seed() -> dict:
    """Registry seed payload. ``dimensions=None`` until verified (refuses embeds)."""
    return {
        "model_key": MODEL_KEY,
        "provider": "local",
        "dimensions": _dims_default(),  # None = UNVERIFIED
        "metric": os.environ.get("EMBD_QWEN3_VL_METRIC", "cosine"),
        "modalities": ["text"],  # multimodal stays off until deployment reports it
        "query_prefix": "",
        "doc_prefix": "",
        "normalize": True,
        "version": "1",
        "is_active": False,  # activate only after verification runbook passes
        "supports_text_embeddings": True,
        "supports_multimodal_embeddings": False,
    }


def verification_status() -> dict:
    return {
        "model_key": MODEL_KEY, "verified": VERIFIED, "note": VERIFICATION_NOTE,
        "dimensions": _dims_default(),
        "how_to_verify": "GET /v1/models + /health + /ready on the embd deployment; "
                         "consult models.dev per catalog policy.",
    }
