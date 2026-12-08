"""Verified model catalog for the self-hosted embedding service.

Revisions pinned 2026-11-10 via Hub API (no re-guessing): entries carry
STATIC metadata only. Output dimensions are NEVER pinned here — the manager
records dims from live inference at load (RC: hardcoded dims hid silent
model swaps). ``metric`` is cosine everywhere (service L2-normalizes).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelSpec:
    model_id: str          # HF repo
    revision: str          # pinned commit sha (default; explicit override allowed)
    license: str
    metric: str = "cosine"
    modalities: tuple[str, ...] = ("text",)
    capabilities: tuple[str, ...] = ("text_embedding",)
    context_length: int = 512
    gated: bool = False    # needs HF_TOKEN at download
    notes: str = ""
    # Planning metadata ONLY (never served, never validated): expected
    # native dims for switch-plan display before a model is activated.
    # Live dims always come from test inference at load/switch.
    dimensions_hint: int | None = None
    # Host-RAM estimate (GB) for the switch memory_warning (non-blocking).
    min_mem_gb: float = 1.0
    # BERT-compatible checkpoint whose text vectors are byte-for-byte
    # servable by TEI (same CLS pooling + L2 norm; measured cosine 1.0 vs ST).
    tei_compatible: bool = False


BGE_SMALL = ModelSpec(
    model_id="BAAI/bge-small-en-v1.5",
    revision="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
    license="MIT",
    context_length=512,
    notes="384d BERT CLS+Normalize; no required prefix; ~127MB safetensors.",
    dimensions_hint=384,
    min_mem_gb=1.0,
    tei_compatible=True,  # plain BERT CLS+Normalize, no prompts
)

EMBEDDING_GEMMA = ModelSpec(
    model_id="google/embeddinggemma-300m",
    revision="57c266a740f537b4dc0581e1b0cda161fdafa75",
    license="Gemma",
    context_length=2048,
    gated=True,
    notes=("768d native (MRL truncation allowed later, serve native now); "
           "needs query-vs-document prompts (encode_query/encode_document); "
           "float32/bf16 only; ~1.27GB; gated license + HF_TOKEN required."),
    dimensions_hint=768,
    min_mem_gb=4.0,
)

QWEN3_VL = ModelSpec(
    model_id="Qwen/Qwen3-VL-Embedding-2B",
    revision="9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda",
    license="Apache-2.0",
    modalities=("text", "multimodal"),
    capabilities=("text_embedding", "image", "multimodal"),
    context_length=32768,
    notes=("2048d native multimodal; served via the wrapped "
           "LocalQwen3VLEmbeddingAdapter (/v1/embed-image stays on this model)."),
    dimensions_hint=2048,
    min_mem_gb=10.0,
)

MINILM = ModelSpec(
    model_id="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    revision="e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
    license="Apache-2.0",
    context_length=128,
    notes="384d mean-pooling, no norm (service normalizes); no prefix; ~449MB.",
    dimensions_hint=384,
    min_mem_gb=1.0,
)

CATALOG: dict[str, ModelSpec] = {s.model_id: s for s in (
    BGE_SMALL, EMBEDDING_GEMMA, QWEN3_VL, MINILM,
)}

DEFAULT_MODEL_ID = BGE_SMALL.model_id
DEFAULT_REVISION = BGE_SMALL.revision

TEXT_RUNTIME_IDS = frozenset({BGE_SMALL.model_id, EMBEDDING_GEMMA.model_id,
                              MINILM.model_id})
QWEN_MODEL_ID = QWEN3_VL.model_id


def get_spec(model_id: str) -> ModelSpec | None:
    return CATALOG.get(model_id)


def default_allowed_models() -> tuple[str, ...]:
    return tuple(CATALOG)
