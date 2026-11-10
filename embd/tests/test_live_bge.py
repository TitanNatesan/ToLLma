"""Live-gated battery: real bge-small-en-v1.5 CPU inference (no fakes).

Runs only with ``TOLLMS_LIVE_EMBD=1`` AND a populated ``EMBD_MODEL_CACHE``
containing the pinned bge-small revision. Covers: single/batch, query-vs-doc
ordering, dims 384, norm 1.0, determinism, restart-persistence, and
bge -> minilm -> back switching when both revisions are cached (else skip).
"""

import math
import os

import pytest

from embd.engine import downloader
from embd.engine.catalog import DEFAULT_MODEL_ID, DEFAULT_REVISION, get_spec
from embd.engine.config import load_config
from embd.engine.manager import ModelManager

BGE = DEFAULT_MODEL_ID
BGE_REV = DEFAULT_REVISION
MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MINILM_REV = get_spec(MINILM).revision


def _live() -> bool:
    if os.environ.get("TOLLMS_LIVE_EMBD") != "1":
        return False
    try:
        cfg = load_config()
    except Exception:
        return False
    return downloader.is_downloaded(cfg.cache_dir, BGE, BGE_REV)


live = pytest.mark.skipif(not _live(), reason=(
    "needs populated EMBD_MODEL_CACHE with bge-small + TOLLMS_LIVE_EMBD=1"))


def _manager() -> ModelManager:
    return ModelManager(load_config())


@live
def test_live_ready_after_startup():
    import asyncio

    manager = _manager()
    asyncio.run(manager.startup())
    assert manager.ready and manager.lifecycle == "READY"
    assert manager.active.dimensions == 384
    assert manager.status()["last_validate_ts"] is not None


@live
def test_live_single_dims_norm_finite():
    import asyncio

    manager = _manager()
    asyncio.run(manager.startup())
    out = asyncio.run(manager.embed_texts(
        ["A woman playing with her dog on a beach at sunset."]))
    assert out["dimensions"] == 384 and len(out["embeddings"]) == 1
    vec = out["embeddings"][0]
    assert all(math.isfinite(x) for x in vec)
    assert math.isclose(sum(x * x for x in vec), 1.0, rel_tol=1e-3)
    assert out["model"] == BGE and out["revision"] == BGE_REV


@live
def test_live_batch_determinism():
    import asyncio

    manager = _manager()
    asyncio.run(manager.startup())
    texts = ["beach sunset", "city skyline at night", "beach sunset"]
    out = asyncio.run(manager.embed_texts(texts))
    vecs = out["embeddings"]
    assert len(vecs) == 3 and all(len(v) == 384 for v in vecs)
    assert vecs[0] == vecs[2]
    assert vecs[0] != vecs[1]


@live
def test_live_query_vs_document_ordering():
    import asyncio

    manager = _manager()
    asyncio.run(manager.startup())
    doc = "The beach at sunset with a dog playing in the surf."
    query_vecs = asyncio.run(manager.embed_texts([doc], kind="query"))
    doc_vecs = asyncio.run(manager.embed_texts([doc], kind="document"))
    other = asyncio.run(manager.embed_texts(
        ["Quantum field theory renormalization group equations."],
        kind="document"))
    same = sum(a * b for a, b in zip(query_vecs["embeddings"][0],
                                     doc_vecs["embeddings"][0]))
    diff = sum(a * b for a, b in zip(query_vecs["embeddings"][0],
                                     other["embeddings"][0]))
    assert same > diff, f"query/doc ordering broken: {same} <= {diff}"


@live
def test_live_restart_persistence_offline(monkeypatch):
    """Restart-persistence: offline reload from the same volume still serves."""
    import asyncio

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    manager = _manager()
    asyncio.run(manager.startup())
    assert manager.ready
    out = asyncio.run(manager.embed_texts(["offline reload probe"]))
    assert out["dimensions"] == 384


@live
def test_live_switch_bge_minilm_back():
    import asyncio

    cfg = load_config()
    if not downloader.is_downloaded(cfg.cache_dir, MINILM, MINILM_REV):
        pytest.skip("minilm revision not cached; switch-back not exercised")
    manager = _manager()
    asyncio.run(manager.startup())
    assert manager.active.model_id == BGE
    switched = asyncio.run(manager.admin_switch(MINILM, MINILM_REV))
    assert switched["model_id"] == MINILM and switched["lifecycle"] == "READY"
    assert switched["dimensions"] == 384
    back = asyncio.run(manager.admin_switch(BGE, BGE_REV))
    assert back["model_id"] == BGE and manager.active.dimensions == 384
    assert back["previous"]["model_id"] == MINILM
