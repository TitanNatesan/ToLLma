"""Model-agnostic embd: config validation, lifecycle, guards, admin, compat.

Hermetic: real ModelManager with stubbed downloader/runtime (no weights, no
network). Live inference lives in test_live_bge.py (gated).
"""

import asyncio
import math
import os

import pytest
from fastapi.testclient import TestClient

from embd.api.app import create_embd_app
from embd.core.exceptions import InvalidConfigurationError
from embd.engine import downloader
from embd.engine.catalog import CATALOG, DEFAULT_MODEL_ID, get_spec
from embd.engine.config import EmbdConfig, load_config
from embd.engine.manager import ModelManager
from embd.engine.types import (
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
)

BGE = DEFAULT_MODEL_ID
BGE_REV = get_spec(BGE).revision
MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def _config(tmp_path, **kw):
    base = dict(model_id=BGE, revision=BGE_REV, cache_dir=str(tmp_path),
                auto_download=False, auto_load=False)
    base.update(kw)
    return EmbdConfig(**base)


class _FakeRuntime:
    """Deterministic 2-d normalized vectors; counts calls (probe detection)."""

    context_length = 512

    def __init__(self):
        self.calls: list[tuple[tuple[str, ...], str]] = []
        self.fail = False

    def load(self):
        pass

    async def embed(self, texts, kind="document"):
        self.calls.append((tuple(texts), kind))
        if self.fail:
            raise EmbeddingModelUnavailableError("fake backend down")
        return [[0.6, 0.8] for _ in texts]


def _stub_ready(monkeypatch, tmp_path, runtime=None, model_id=BGE):
    """READY manager: stubbed download + runtime build (no weights)."""
    runtime = runtime or _FakeRuntime()

    async def _fake_load(self):
        raise AssertionError("unpatched path")

    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": BGE_REV, "bytes": 1})
    monkeypatch.setattr(downloader, "snapshot_path_for",
                        lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(downloader, "is_downloaded",
                        lambda *a, **k: True)
    monkeypatch.setattr(downloader, "cache_bytes",
                        lambda *a, **k: 123456)
    monkeypatch.setattr(ModelManager, "_build_runtime",
                        lambda self, mid, rev, snap: ("st-text", runtime))
    manager = ModelManager(_config(tmp_path, model_id=model_id))
    assert asyncio.run(manager._load_active(model_id, BGE_REV)) is True
    assert manager.ready and manager.lifecycle == "READY"
    assert manager.active.dimensions == 2  # live-detected, never hardcoded
    return manager, runtime


def _app(manager, token="secret"):
    return create_embd_app(config=manager._config, token=token, manager=manager)


def _auth(token="secret"):
    return {"Authorization": f"Bearer {token}"}


# --- config validation (fail-closed, never silent fallback) -----------------

def test_config_defaults_pin_bge(monkeypatch, tmp_path):
    for v in ("EMBD_MODEL_ID", "EMBD_MODEL_REVISION", "EMBD_DEVICE",
              "EMBD_PRECISION", "EMBD_MAX_BATCH_SIZE", "EMBD_MAX_CONCURRENCY",
              "EMBD_MAX_SEQUENCE_LENGTH", "EMBD_ALLOWED_MODELS", "EMBD_QUERY_PREFIX",
              "EMBD_DOC_PREFIX"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("EMBD_MODEL_CACHE", str(tmp_path))
    cfg = load_config()
    assert cfg.model_id == BGE and cfg.revision == BGE_REV
    assert cfg.device == "cpu" and cfg.precision == "float32"
    assert cfg.max_batch_size == 32 and cfg.max_concurrency == 2
    assert cfg.max_sequence_length is None and cfg.normalize is True
    assert set(cfg.allowed_models) == set(CATALOG)


def test_config_rejects_unknown_model_id(monkeypatch):
    monkeypatch.setenv("EMBD_MODEL_ID", "openai/text-embedding-3-small")
    with pytest.raises(InvalidConfigurationError):
        load_config()


def test_config_rejects_bad_precision_device_batch(monkeypatch):
    monkeypatch.setenv("EMBD_PRECISION", "int8")
    with pytest.raises(InvalidConfigurationError):
        load_config()
    monkeypatch.setenv("EMBD_PRECISION", "float32")
    monkeypatch.setenv("EMBD_DEVICE", "cuda")
    with pytest.raises(InvalidConfigurationError):
        load_config()
    monkeypatch.delenv("EMBD_DEVICE", raising=False)
    monkeypatch.setenv("EMBD_MAX_BATCH_SIZE", "0")
    with pytest.raises(InvalidConfigurationError):
        load_config()


def test_config_rejects_allowed_list_mismatch(monkeypatch):
    monkeypatch.setenv("EMBD_ALLOWED_MODELS", MINILM)
    with pytest.raises(InvalidConfigurationError):
        load_config()  # default bge not in the allowlist
    monkeypatch.setenv("EMBD_ALLOWED_MODELS", f"{BGE},ghost-model")
    with pytest.raises(InvalidConfigurationError):
        load_config()  # unknown entry in the allowlist


# --- lifecycle: READY only after test inference; /ready has no probe --------

def test_ready_503_when_unconfigured(tmp_path):
    manager = ModelManager(_config(tmp_path))
    assert manager.lifecycle == "CONFIGURED" and not manager.ready
    client = TestClient(_app(manager))
    r = client.get("/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["ready"] is False and body["lifecycle"] == "CONFIGURED"
    assert "last_validate_ts" in body  # verdict carries the timestamp key


def test_ready_200_flag_only_no_inference(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    before = len(runtime.calls)
    r = client.get("/ready")
    assert r.status_code == 503 or r.status_code == 200
    assert r.status_code == 200 and r.json()["ready"] is True
    assert r.json()["lifecycle"] == "READY"
    assert len(runtime.calls) == before  # RC-3: probe runs NO inference


def test_health_open_liveness_and_gated_inventory(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/health", headers=_auth()).json() == {
        "status": "ok", "model_keys": [BGE]}


# --- guards (kept): item cap, batch cap, 4MiB pre-inference, unknown 404 -----

def test_internal_auth_denial(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    assert client.post("/v1/embeddings",
                       json={"input": ["a"]}).status_code == 401
    assert client.post("/v1/embeddings", json={"input": ["a"]},
                       headers=_auth("wrong")).status_code == 401
    assert client.get("/v1/status").status_code == 401
    assert client.get("/v1/models").status_code == 401


def test_embeddings_roundtrip_shape(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    r = client.post("/v1/embeddings", json={"input": ["hello"], "kind": "query"},
                    headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == BGE and body["revision"] == BGE_REV
    assert body["dimensions"] == 2 and len(body["embeddings"]) == 1
    assert body["usage"] == {"input_texts": 1}
    assert body["request_id"] and body["took_ms"] >= 0
    for vec in body["embeddings"]:
        assert math.isclose(sum(v * v for v in vec), 1.0)


def test_embeddings_model_param_mismatch_is_404(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    r = client.post("/v1/embeddings", json={"model": "ghost", "input": ["a"]},
                    headers=_auth())
    assert r.status_code == 404  # unknown key: MODEL_NOT_FOUND, never fallback


def test_batch_cap_and_item_cap_rejected(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    before = len(runtime.calls)  # readiness probe already ran
    over = {"input": [f"t{i}" for i in range(129)]}
    assert client.post("/v1/embeddings", json=over, headers=_auth()
                       ).status_code == 422
    big = {"input": ["a" * 15001]}
    assert client.post("/v1/embeddings", json=big, headers=_auth()
                       ).status_code == 422
    assert len(runtime.calls) == before  # rejected before any inference


def test_total_bytes_rejected_pre_inference(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    batch = {"input": ["中" * 15000 for _ in range(128)]}
    before = len(runtime.calls)
    r = client.post("/v1/embeddings", json=batch, headers=_auth())
    assert r.status_code == 422, r.text
    assert len(runtime.calls) == before


def test_max_shaped_batch_passes(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    batch = {"input": ["a" * 15000 for _ in range(128)]}
    before = len(runtime.calls)
    r = client.post("/v1/embeddings", json=batch, headers=_auth())
    assert r.status_code == 200, r.text
    # Internally chunked at MAX_BATCH_SIZE=32 -> 4 backend calls.
    assert len(runtime.calls) - before == 4


# --- legacy compat: /v1/embed kept on the same engine ------------------------

def test_legacy_embed_same_engine_and_deprecated(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    for key in (BGE, "platform-default"):
        r = client.post("/v1/embed",
                        json={"model_key": key, "inputs": ["hello"]},
                        headers=_auth())
        assert r.status_code == 200, (key, r.text)
        assert r.json()["dimensions"] == 2
        assert r.headers.get("Deprecation") == "true"
    # dropped qwen alias: 404 with a hint naming the serving model + dims
    r = client.post("/v1/embed",
                    json={"model_key": "qwen3-vl-embedding-2b",
                          "inputs": ["hello"]},
                    headers=_auth())
    assert r.status_code == 404, r.text
    assert BGE in r.text and "2" in r.text
    r = client.post("/v1/embed",
                    json={"model_key": "ghost", "inputs": ["hello"]},
                    headers=_auth())
    assert r.status_code == 404


# --- images: 422 unless active model multimodal ------------------------------

def test_embed_image_422_on_text_only_active(monkeypatch, tmp_path):
    import base64
    import io
    from PIL import Image

    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(buf, format="PNG")
    png = base64.b64encode(buf.getvalue()).decode()
    r = client.post("/v1/embed-image",
                    json={"model_key": BGE, "images_b64": [png]},
                    headers=_auth())
    assert r.status_code == 422  # active bge has no image capability
    # Corrupt bytes are 422 even though the model also lacks capability.
    r2 = client.post("/v1/embed-image",
                     json={"model_key": BGE, "images_b64": ["nope!"]},
                     headers=_auth())
    assert r2.status_code == 422


# --- status / models / downloads ----------------------------------------------

def test_status_models_downloads_shapes(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    status = client.get("/v1/status", headers=_auth()).json()
    assert status["model_id"] == BGE and status["revision"] == BGE_REV
    assert status["lifecycle"] == "READY" and status["dimensions"] == 2
    assert status["device"] == "cpu" and status["precision"] == "float32"
    assert "text_embedding" in status["capabilities"]
    assert status["context_length"] == 512
    assert status["loading"] is False and status["last_error"] == ""
    assert status["requests_total"] >= 0 and status["uptime_s"] >= 0
    assert set(status["cache"]) == {"downloaded", "bytes"}
    models = client.get("/v1/models", headers=_auth()).json()
    assert {m["model_id"] for m in models} == set(CATALOG)
    bge = next(m for m in models if m["model_id"] == BGE)
    assert bge["active"] is True and bge["downloaded"] is True
    assert bge["dimensions"] == 2  # live-detected on the active model
    rest = [m for m in models if m["model_id"] != BGE]
    assert all(m["active"] is False and m["dimensions"] is None for m in rest)
    downloads = client.get("/v1/admin/downloads", headers=_auth()).json()
    assert {d["model_id"] for d in downloads} == set(CATALOG)


# --- admin switch: commit-or-keep + allowlist ----------------------------------

def test_switch_failure_preserves_active(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))

    def _boom(self, mid, rev, snap):
        raise EmbeddingModelUnavailableError("new weights broken")

    monkeypatch.setattr(ModelManager, "_build_runtime", _boom)
    r = client.post("/v1/admin/switch", json={"model_id": MINILM},
                    headers=_auth())
    assert r.status_code == 503, r.text
    assert manager.lifecycle == "READY"  # kept, not FAILED
    assert manager.active.model_id == BGE  # active preserved
    assert manager.ready


def test_switch_outside_allowlist_rejected_422(monkeypatch, tmp_path):
    manager = ModelManager(_config(tmp_path, allowed_models=(BGE,)))
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not download")))
    client = TestClient(_app(manager))
    r = client.post("/v1/admin/switch", json={"model_id": MINILM},
                    headers=_auth())
    assert r.status_code == 422, r.text
    r2 = client.post("/v1/admin/switch", json={"model_id": "ghost-model"},
                     headers=_auth())
    assert r2.status_code in (404, 422)


def test_switch_success_commits_and_keeps_previous(monkeypatch, tmp_path):
    new_runtime = _FakeRuntime()
    calls = {"n": 0}

    def _build(self, mid, rev, snap):
        calls["n"] += 1
        if calls["n"] == 1:
            return ("st-text", _FakeRuntime())
        return ("st-text", new_runtime)

    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": MINILM, "bytes": 1})
    monkeypatch.setattr(downloader, "snapshot_path_for",
                        lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(downloader, "is_downloaded",
                        lambda *a, **k: True)
    monkeypatch.setattr(downloader, "cache_bytes",
                        lambda *a, **k: 123456)
    monkeypatch.setattr(ModelManager, "_build_runtime", _build)
    manager = ModelManager(_config(tmp_path))
    assert asyncio.run(manager._load_active(BGE, BGE_REV)) is True
    client = TestClient(_app(manager))
    r = client.post("/v1/admin/switch", json={"model_id": MINILM},
                    headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model_id"] == MINILM and body["lifecycle"] == "READY"
    assert body["previous"] == {"model_id": BGE, "revision": BGE_REV}
    assert manager.active.model_id == MINILM


def test_admin_download_allowlist_and_benchmark(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": BGE_REV, "bytes": 123})
    client = TestClient(_app(manager))
    r = client.post("/v1/admin/download", json={"model_id": BGE},
                    headers=_auth())
    assert r.status_code == 200 and r.json()["bytes"] == 123
    b = client.post("/v1/admin/benchmark", json={"texts": ["a", "b"]},
                    headers=_auth())
    assert b.status_code == 200, b.text
    body = b.json()
    assert body["dims"] == 2 and body["device"] == "cpu"
    assert body["batch_ms"] >= 0 and body["per_input_ms"] >= 0


# --- fail-closed without network (blocked transport) --------------------------

@pytest.fixture()
def no_network(monkeypatch):
    import socket as _socket

    _real_socket = _socket.socket

    def _blocked(family=None, *a, **k):
        if family in (_socket.AF_INET, _socket.AF_INET6, None):
            raise OSError("blocked-transport: local path must not dial out")
        return _real_socket(family, *a, **k)

    monkeypatch.setattr(_socket, "socket", _blocked)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    yield


def test_startup_fail_closed_offline_never_ready(no_network, tmp_path):
    manager = ModelManager(_config(tmp_path, auto_download=True,
                                   auto_load=True))
    asyncio.run(manager.startup())
    assert manager.lifecycle == "FAILED" and not manager.ready
    assert manager._last_error  # actionable, sanitized
    client = TestClient(_app(manager))
    assert client.get("/ready").status_code == 503
    r = client.post("/v1/embeddings", json={"input": ["a"]}, headers=_auth())
    assert r.status_code == 503


def test_gated_model_without_token_is_actionable(monkeypatch, tmp_path):
    import huggingface_hub

    def _gated(*a, **k):
        raise RuntimeError("401 Client Error: gated repo")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _gated)
    with pytest.raises(RuntimeError, match="HF_TOKEN"):
        downloader.ensure_model_cached(
            "google/embeddinggemma-300m", "57c266a740f537b4dc0581e1b0cda161fdafa75",
            str(tmp_path), None)


# --- seam regressions (live-proven 2026-11-10; hermetic here) ------------------

def test_status_reports_serving_not_configured(monkeypatch, tmp_path):
    """Status follows the ACTIVE model across a switch (was CONFIGURED id)."""
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    assert client.get("/v1/status", headers=_auth()).json()["model_id"] == BGE
    r = client.post("/v1/admin/switch", json={"model_id": MINILM},
                    headers=_auth())
    assert r.status_code == 200, r.text
    status = client.get("/v1/status", headers=_auth()).json()
    assert status["model_id"] == MINILM
    assert status["dimensions"] == manager.active.dimensions == 2
    assert status["revision"] == manager.active.revision


def test_catalog_carries_static_dimensions_hint():
    """Planning metadata only: bge 384, gemma 768, minilm 384, qwen 2048."""
    from embd.engine.catalog import CATALOG as _C
    hints = {k: v.dimensions_hint for k, v in _C.items()}
    assert hints == {
        "BAAI/bge-small-en-v1.5": 384,
        "google/embeddinggemma-300m": 768,
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
        "Qwen/Qwen3-VL-Embedding-2B": 2048,
    }


def test_revision_pattern_rejects_traversal(monkeypatch, tmp_path):
    manager, _ = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    for route in ("/v1/admin/download", "/v1/admin/switch"):
        r = client.post(route, json={"model_id": BGE,
                                     "revision": "../../etc/passwd"},
                        headers=_auth())
        assert r.status_code == 422, (route, r.text)
        r = client.post(route, json={"model_id": BGE,
                                     "revision": "has space!"},
                        headers=_auth())
        assert r.status_code == 422, (route, r.text)


def test_downloader_rejects_path_escape(tmp_path):
    from embd.engine import downloader as _d
    with pytest.raises(ValueError):
        _d.marker_name(BGE, "../../evil")
    with pytest.raises(ValueError):
        _d.marker_name(BGE, "ok/needs-no-slash")
    # model_id slashes are neutralized to "--" (safe by construction); a
    # revision with enough ".." to leave the cache dir must raise.
    with pytest.raises(ValueError):
        _d.snapshot_path_for(str(tmp_path), BGE,
                             "../../../../../../tmp/evil")
    # sane ids still resolve inside the cache dir
    import os as _os
    p = _d.snapshot_path_for(str(tmp_path), BGE, get_spec(BGE).revision)
    assert p is None or _os.path.abspath(p).startswith(
        _os.path.abspath(str(tmp_path)))


def test_disk_preflight_refuses_when_full(monkeypatch, tmp_path):
    import shutil as _shutil
    from embd.engine import downloader as _d
    with pytest.raises(RuntimeError, match="EMBD_MIN_FREE_GB"):
        _d.check_free_space(str(tmp_path), 10 ** 9)  # absurd floor always trips
    usage = _shutil.disk_usage(str(tmp_path))
    free_gb = usage.free / (1024 ** 3)
    if free_gb > 0.001:  # floor 0 always passes on a real fs
        _d.check_free_space(str(tmp_path), 0)


def test_config_prefix_and_seq_clamps(monkeypatch, tmp_path):
    monkeypatch.setenv("EMBD_MODEL_CACHE", str(tmp_path))
    monkeypatch.setenv("EMBD_QUERY_PREFIX", "x" * 257)
    with pytest.raises(InvalidConfigurationError):
        load_config()
    monkeypatch.setenv("EMBD_QUERY_PREFIX", "")
    monkeypatch.setenv("EMBD_DOC_PREFIX", "y" * 300)
    with pytest.raises(InvalidConfigurationError):
        load_config()
    monkeypatch.setenv("EMBD_DOC_PREFIX", "")
    monkeypatch.setenv("EMBD_MAX_SEQUENCE_LENGTH", "99999")  # bge ctx is 512
    with pytest.raises(InvalidConfigurationError):
        load_config()


def test_st_runtime_no_remote_code_qwen_yes(monkeypatch, tmp_path):
    """Plain ST models load with trust_remote_code=False; Qwen keeps True."""
    import sys as _sys
    import types as _types
    from embd.engine.runtime import STTextRuntime

    seen: dict = {}

    class _FakeST:
        max_seq_length = 512

        def __init__(self, *a, **k):
            seen.update(k)

        def load(self):
            pass

    _st_mod = _types.ModuleType("sentence_transformers")
    _st_mod.SentenceTransformer = _FakeST
    monkeypatch.setitem(_sys.modules, "sentence_transformers", _st_mod)
    rt = STTextRuntime(str(tmp_path))
    rt.load()
    assert seen.get("trust_remote_code") is False

    from embd.engine import adapters as _ad
    import inspect as _insp
    src = _insp.getsource(_ad.LocalQwen3VLEmbeddingAdapter._load_model)
    assert "trust_remote_code=True" in src


def test_benchmark_texts_contract_and_byte_guard(monkeypatch, tmp_path):
    manager, runtime = _stub_ready(monkeypatch, tmp_path)
    client = TestClient(_app(manager))
    r = client.post("/v1/admin/benchmark", json={"texts": ["hello"]},
                    headers=_auth())
    assert r.status_code == 200, r.text
    assert r.json()["dims"] == 2
    before = len(runtime.calls)
    big = {"texts": ["中" * 15000 for _ in range(128)]}
    assert client.post("/v1/admin/benchmark", json=big,
                       headers=_auth()).status_code == 422
    assert len(runtime.calls) == before  # rejected before any inference


def test_token_passed_explicitly_never_via_env(monkeypatch, tmp_path):
    """snapshot_download receives token= explicitly; HF_TOKEN env untouched."""
    from embd.engine import downloader as _d
    seen: dict = {}
    before = dict(os.environ)

    def _fake_download(**kwargs):
        seen.update(kwargs)
        snap = os.path.join(str(tmp_path), "hub",
                            "models--m", "snapshots", "r")
        os.makedirs(snap, exist_ok=True)
        open(os.path.join(snap, "model.safetensors"), "w").write("x")
        open(os.path.join(snap, "config.json"), "w").write("{}")
        return snap

    import huggingface_hub as _hub
    monkeypatch.setattr(_hub, "snapshot_download", _fake_download)
    monkeypatch.setenv("HF_TOKEN", "env-sentinel-never-used")
    out = _d.ensure_model_cached("m", "r", str(tmp_path), hf_token="explicit")
    assert seen.get("token") == "explicit"
    assert os.environ.get("HF_TOKEN") == "env-sentinel-never-used"
    assert out["revision"] == "r"


def test_memory_warning_when_host_ram_low(monkeypatch):
    from embd.engine.manager import _memory_warning
    monkeypatch.setattr("embd.engine.manager._host_total_ram_gb", lambda: 0.5)
    warn = _memory_warning("Qwen/Qwen3-VL-Embedding-2B")  # needs 10GB
    assert warn and "0.5GB" in warn
    monkeypatch.setattr("embd.engine.manager._host_total_ram_gb", lambda: 64.0)
    assert _memory_warning("Qwen/Qwen3-VL-Embedding-2B") is None
    assert _memory_warning("BAAI/bge-small-en-v1.5") is None  # needs 1GB
