"""Embedding engine unit contracts (manager era).

Hermetic: error taxonomy (types.py, still live) + catalog policy. The
pre-refactor resolution/registry/remote-adapter/old-engine suites were
retired with their modules (see EMBD_CODE_CLEANUP_REPORT.md); the manager
contract is covered by test_model_agnostic.py.
"""

from embd.engine.catalog import ModelSpec, QWEN3_VL
from embd.engine.types import (
    EmbeddingModelNotFoundError,
    normalize_embedding_error,
)


def test_normalize_passthrough_and_timeout():
    err = EmbeddingModelNotFoundError("x")
    assert normalize_embedding_error(err) is err
    mapped = normalize_embedding_error(TimeoutError("slow"))
    assert mapped.code.value == "TIMEOUT"


# --- Qwen3-VL-Embedding-2B catalog spec: static metadata, dims from live ---

def test_qwen_catalog_spec_and_live_dims_policy():
    # Metadata verified live 2026-11-10 against the Hub (pinned revision,
    # Apache-2.0, ST integration, native 2048 dims, cosine). The catalog
    # carries static metadata only: live dims are recorded by the manager
    # from test inference at load/switch, never pinned here.
    assert QWEN3_VL.model_id == "Qwen/Qwen3-VL-Embedding-2B"
    assert QWEN3_VL.revision == "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda"
    assert QWEN3_VL.license == "Apache-2.0"
    assert QWEN3_VL.dimensions_hint == 2048
    assert QWEN3_VL.metric == "cosine"
    assert set(QWEN3_VL.capabilities) >= {
        "text_embedding", "image", "multimodal"}
    assert "multimodal" in QWEN3_VL.modalities
    assert "dimensions" not in ModelSpec.__dataclass_fields__
