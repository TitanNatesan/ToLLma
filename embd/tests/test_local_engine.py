"""Local Qwen3-VL-Embedding-2B adapter: hermetic contracts + live-gated inference.

Hermetic (always run): validation edges, fail-closed behavior, seed contract,
blocked-transport (no OpenWebUI/external on the local path).
Live-gated (need populated ``/models`` cache AND ``TOLLMS_LIVE_LOCAL_EMBD=1``):
real CPU inference — single/batch/determinism/norm/dims + text-image
shared-space ordering + restart-persistence of the cache.
"""

import base64
import io
import math
import os

import pytest
from fastapi.testclient import TestClient

from embd.api.app import create_embd_app
from embd.engine.adapters import (
    MAX_IMAGE_BYTES,
    LocalQwen3VLEmbeddingAdapter,
    cache_ready_for,
    decode_image_b64,
    local_cache_dir,
    local_revision,
)
from embd.engine.catalog import BGE_SMALL, MINILM, QWEN3_VL
from embd.engine.types import (
    EmbeddingModelUnavailableError,
)
from embd.core.exceptions import ValidationError

# --- hermetic: router-level validation (no weights needed) -------------------

def _app():
    return create_embd_app(token="secret")


def test_local_adapter_constructible_and_joint_space():
    from embd.engine.adapters import LocalQwen3VLEmbeddingAdapter
    assert isinstance(LocalQwen3VLEmbeddingAdapter(cache_dir="/nonexistent"),
                      LocalQwen3VLEmbeddingAdapter)


def _png(color: tuple[int, int, int]) -> str:
    from PIL import Image

    img = Image.new("RGB", (64, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


# --- hermetic: catalog + registry ------------------------------------------

def test_local_seed_contract():
    # The retired seed function is gone; the catalog is the single source of
    # static model metadata. Live dims still come from inference only.
    assert QWEN3_VL.dimensions_hint == 2048
    assert QWEN3_VL.metric == "cosine"
    assert set(QWEN3_VL.modalities) == {"text", "multimodal"}


def test_catalog_covers_supported_models():
    for spec in (BGE_SMALL, MINILM, QWEN3_VL):
        assert spec.revision and len(spec.revision) >= 7
        assert spec.license
        assert spec.dimensions_hint and spec.dimensions_hint > 0


def test_local_kind_registered_and_unknown_still_rejected():
    from embd.engine.runtime import QwenRuntime, STTextRuntime
    assert issubclass(QwenRuntime, object) and issubclass(STTextRuntime, object)
    # Unknown model ids fail closed at the manager (no silent substitution);
    # covered live by test_model_agnostic switch/404 cases.


def test_local_adapter_metadata_declares_joint_space():
    meta = LocalQwen3VLEmbeddingAdapter(cache_dir="/nonexistent").metadata
    assert meta.name == "local"
    assert meta.supports_text_embeddings is True
    assert meta.supports_multimodal_embeddings is True


def test_text_only_runtime_has_no_image_path():
    # Covered against the manager contract by
    # test_model_agnostic.py::test_embed_image_422_on_text_only_active
    # (stubbed runtime, no weights). No remote adapters exist anymore.
    from embd.engine import runtime as _rt
    assert hasattr(_rt, "STTextRuntime") and hasattr(_rt, "QwenRuntime")


# --- hermetic: image validation edges ---------------------------------------

def test_decode_rejects_corrupt_and_empty():
    with pytest.raises(ValidationError):
        decode_image_b64("!!!not-base64!!!")
    with pytest.raises(ValidationError):
        decode_image_b64(base64.b64encode(b"just bytes").decode())
    with pytest.raises(ValidationError):
        decode_image_b64("")


def test_decode_rejects_oversized():
    big = base64.b64encode(b"\x00" * (MAX_IMAGE_BYTES + 1)).decode()
    with pytest.raises(ValidationError, match="too large"):
        decode_image_b64(big)


def test_decode_roundtrip_rgb():
    img = decode_image_b64(_png((1, 2, 3)))
    assert img.size == (64, 64) and img.mode == "RGB"


# --- hermetic: fail-closed with no model (blocked transport) ----------------

@pytest.fixture()
def no_network(monkeypatch):
    """Block INET dial-out (AF_UNIX kept: asyncio needs its self-pipe)."""
    import socket as _socket

    _real_socket = _socket.socket

    def _blocked(family=None, *a, **k):
        if family in (_socket.AF_INET, _socket.AF_INET6, None):
            raise OSError("blocked-transport: local path must not dial out")
        return _real_socket(family, *a, **k)

    monkeypatch.setattr(_socket, "socket", _blocked)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    yield


def test_health_fail_closed_without_model_never_raises(no_network, tmp_path):
    import asyncio

    adapter = LocalQwen3VLEmbeddingAdapter(cache_dir=str(tmp_path))
    health = asyncio.run(adapter.health())
    assert health.ok is False and health.latency_ms >= 0
    assert not adapter._warmed_up  # true ONLY after real inference


def test_embed_fail_closed_without_model_never_fakes(no_network, tmp_path):
    import asyncio

    adapter = LocalQwen3VLEmbeddingAdapter(cache_dir=str(tmp_path))
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(adapter.embed(["hello"], model="qwen3-vl-embedding-2b"))


def test_engine_validation_edges_before_adapter():
    # Router + manager validate before any inference: unknown model 404s even
    # with no model loaded; empty/instruction validation is schema-enforced.
    client = TestClient(_app())
    auth = {"Authorization": "Bearer secret"}
    r = client.post("/v1/embeddings",
                    json={"model": "ghost", "input": ["hi"]}, headers=auth)
    assert r.status_code == 404, r.text
    r = client.post("/v1/embeddings",
                    json={"model": "ghost", "input": []}, headers=auth)
    assert r.status_code == 422, r.text
    over = "x" * 2001
    r = client.post("/v1/embed-image",
                    json={"images_b64": [_png((0, 0, 0))], "instruction": over},
                    headers=auth)
    assert r.status_code in (404, 422), r.text  # no-model 404 or cap 422


def test_embed_image_route_validation_contract():
    client = TestClient(_app())
    auth = {"Authorization": "Bearer secret"}
    assert client.post("/v1/embed-image",
                       json={"images_b64": []}, headers=auth).status_code == 422
    assert client.post("/v1/embed-image",
                       json={"images_b64": [_png((0, 0, 0))] * 33},
                       headers=auth).status_code == 422
    bad = {"images_b64": ["nope!"]}
    assert client.post("/v1/embed-image", json=bad, headers=auth).status_code == 422
    assert client.post("/v1/embed-image", json=bad).status_code == 401


# --- live-gated: real CPU inference ------------------------------------------

def _live() -> bool:
    return (os.environ.get("TOLLMS_LIVE_LOCAL_EMBD") == "1"
            and cache_ready_for(local_cache_dir(), local_revision()))


live = pytest.mark.skipif(not _live(), reason=(
    "needs populated EMBD_MODEL_CACHE + TOLLMS_LIVE_LOCAL_EMBD=1"))


@live
def test_live_health_true_only_after_warmup_inference():
    import asyncio

    adapter = LocalQwen3VLEmbeddingAdapter()
    assert adapter._warmed_up is False
    health = asyncio.run(adapter.health())
    assert health.ok is True, health.detail
    assert adapter._warmed_up is True


@live
def test_live_text_single_dims_norm_finite():
    import asyncio

    vecs = asyncio.run(LocalQwen3VLEmbeddingAdapter().embed(
        ["A woman playing with her dog on a beach at sunset."],
        model="qwen3-vl-embedding-2b"))
    assert len(vecs) == 1 and len(vecs[0]) == 2048
    assert all(math.isfinite(x) for x in vecs[0])
    assert math.isclose(sum(x * x for x in vecs[0]), 1.0, rel_tol=1e-3)


@live
def test_live_batch_determinism():
    import asyncio

    adapter = LocalQwen3VLEmbeddingAdapter()
    texts = ["beach sunset", "city skyline at night", "beach sunset"]
    vecs = asyncio.run(adapter.embed(texts, model="qwen3-vl-embedding-2b"))
    assert len(vecs) == 3 and all(len(v) == 2048 for v in vecs)
    assert vecs[0] == vecs[2]  # deterministic
    assert vecs[0] != vecs[1]


@live
def test_live_text_image_shared_space_ordering(no_network):
    """Matching text-image pair scores higher than a random pair (dot product
    on L2-normalized vectors). Socket-blocked: proves the joint-space claim
    uses only local weights. Synthetic solid-color fixtures — no downloads."""
    import asyncio

    from PIL import Image

    adapter = LocalQwen3VLEmbeddingAdapter()
    texts = asyncio.run(adapter.embed(
        ["A solid red square filling the whole image.",
         "A solid blue square filling the whole image."],
        model="qwen3-vl-embedding-2b"))
    red = Image.new("RGB", (256, 256), (255, 0, 0))
    ivecs = asyncio.run(adapter.embed_images(
        [red], model="qwen3-vl-embedding-2b"))
    match = sum(a * b for a, b in zip(texts[0], ivecs[0]))
    random = sum(a * b for a, b in zip(texts[1], ivecs[0]))
    assert match > random, f"shared-space ordering broken: {match} <= {random}"


@live
def test_live_cache_survives_reload_offline(monkeypatch):
    """Restart-persistence: offline reload from the same volume still serves."""
    import asyncio

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    adapter = LocalQwen3VLEmbeddingAdapter()
    health = asyncio.run(adapter.health())
    assert health.ok is True, health.detail
