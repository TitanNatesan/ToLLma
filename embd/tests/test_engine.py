"""Phase 3 (3.2–3.4): embedding engine — resolution, adapters, internal API.

Isolated: mock httpx transports only, no live models, no DB rows (registry
is in-memory until the embedding_models table lands).
"""

import math

import httpx
import pytest
from fastapi.testclient import TestClient

from embd.api.app import create_embd_app
from embd.api.service import InMemoryRegistry
from embd.engine.adapters import (
    CustomEndpointEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    build_adapter,
)
from embd.engine.defaults import (
    MODEL_KEY as QWEN_KEY,
    qwen3_vl_embedding_seed,
    verification_status,
)
from embd.engine.resolution import resolve_embedding_model
from embd.engine.service import EmbeddingService
from embd.engine.types import (
    EmbeddingAuthError,
    EmbeddingCapabilityError,
    EmbeddingDimensionError,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    EmbeddingModelInfo,
    normalize_embedding_error,
)

ROWS = [
    {"model_key": "platform-default", "provider": "local", "dimensions": 4,
     "modalities": ["text"], "is_active": True},
    {"model_key": "org-model", "provider": "local", "dimensions": 4,
     "modalities": ["text"], "is_active": True},
    {"model_key": "user-model", "provider": "local", "dimensions": 4,
     "modalities": ["text"], "is_active": True},
    {"model_key": "resource-model", "provider": "local", "dimensions": 4,
     "modalities": ["text"], "is_active": True},
]


def _reg(rows=ROWS):
    return InMemoryRegistry(rows)


# --- 3.2 resolution precedence: resource → user → org → platform ---

@pytest.mark.parametrize(("kwargs", "expected"), [
    ({"resource_pin": "resource-model", "user_override": "user-model",
      "org_default": "org-model"}, "resource-model"),
    ({"user_override": "user-model", "org_default": "org-model"}, "user-model"),
    ({"org_default": "org-model"}, "org-model"),
    ({}, "platform-default"),
])
def test_resolution_precedence(kwargs, expected):
    row = resolve_embedding_model(_reg(), platform_default="platform-default", **kwargs)
    assert row.model_key == expected


def test_explicit_unknown_key_fails_clearly_never_falls_back():
    with pytest.raises(EmbeddingModelNotFoundError):
        resolve_embedding_model(_reg(), platform_default="platform-default",
                                user_override="no-such-model")


def test_inactive_row_fails_closed():
    reg = InMemoryRegistry([{"model_key": "m", "dimensions": 4, "is_active": False}])
    with pytest.raises(EmbeddingModelUnavailableError):
        resolve_embedding_model(reg, platform_default="m")


def test_unverified_dims_refuses_to_serve():
    reg = InMemoryRegistry([{"model_key": "m", "dimensions": None, "is_active": True}])
    with pytest.raises(EmbeddingModelUnavailableError):
        resolve_embedding_model(reg, platform_default="m")


# --- 3.3 capability validation: supports_text/multimodal_embeddings ---

def test_multimodal_rejected_on_text_only_row():
    with pytest.raises(EmbeddingCapabilityError):
        resolve_embedding_model(_reg(), platform_default="platform-default",
                                modality="multimodal")


def test_explicit_capability_flags_honored():
    reg = InMemoryRegistry([
        {"model_key": "mm", "dimensions": 4, "modalities": ["text"],
         "supports_multimodal_embeddings": True},
        {"model_key": "no-text", "dimensions": 4, "modalities": ["text", "multimodal"],
         "supports_text_embeddings": False},
    ])
    assert resolve_embedding_model(reg, platform_default="mm",
                                   modality="multimodal").model_key == "mm"
    with pytest.raises(EmbeddingCapabilityError):
        resolve_embedding_model(reg, platform_default="no-text", modality="text")


# --- 3.3 adapter unit tests (mock transport) ---

def _ok_handler(request: httpx.Request) -> httpx.Response:
    import json
    n = len(json.loads(request.content)["input"])
    return httpx.Response(200, json={"data": [
        {"embedding": [0.5] * 4} for _ in range(n)]})


def test_openai_adapter_success_and_prefix_passthrough():
    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url="http://mock", transport=httpx.MockTransport(_ok_handler))
    import asyncio
    vecs = asyncio.run(adapter.embed(["a", "b"], model="m"))
    assert len(vecs) == 2 and len(vecs[0]) == 4


def test_openai_adapter_count_mismatch_raises():
    def short(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [1.0]}]})

    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url="http://mock", transport=httpx.MockTransport(short))
    import asyncio
    with pytest.raises(Exception):
        asyncio.run(adapter.embed(["a", "b"], model="m"))


@pytest.mark.parametrize(("status", "exc"), [
    (401, EmbeddingAuthError), (404, EmbeddingModelNotFoundError),
    (500, EmbeddingModelUnavailableError), (503, EmbeddingModelUnavailableError),
])
def test_openai_adapter_error_normalization(status, exc):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="boom")

    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url="http://mock", transport=httpx.MockTransport(handler))
    import asyncio
    with pytest.raises(exc):
        asyncio.run(adapter.embed(["a"], model="m"))


def test_adapter_health_never_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url="http://mock", transport=httpx.MockTransport(handler))
    import asyncio
    health = asyncio.run(adapter.health())
    assert health.ok is False and health.latency_ms >= 0


def test_custom_adapter_default_shape():
    def handler(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.content)
        assert set(body) == {"model", "inputs", "kind"}
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    adapter = CustomEndpointEmbeddingAdapter(
        base_url="http://mock", transport=httpx.MockTransport(handler))
    import asyncio
    assert asyncio.run(adapter.embed(["a"], model="m")) == [[1.0, 0.0]]


def test_build_adapter_unknown_kind_never_substitutes():
    with pytest.raises(ValueError):
        build_adapter("qwen-hardcoded")


def test_normalize_passthrough_and_timeout():
    err = EmbeddingModelNotFoundError("x")
    assert normalize_embedding_error(err) is err
    mapped = normalize_embedding_error(TimeoutError("slow"))
    assert mapped.code.value == "TIMEOUT"


# --- engine: prefixes, batching, dims guard, normalize ---

class _FakeAdapter(OpenAICompatibleEmbeddingAdapter):
    def __init__(self, dims=4):
        super().__init__(base_url="http://fake")
        self.calls: list[list[str]] = []
        self._dims = dims

    async def embed(self, inputs, *, model, kind="document"):
        self.calls.append(list(inputs))
        return [[3.0] * self._dims for _ in inputs]

    async def health(self):
        from embd.engine.adapters import AdapterHealth
        return AdapterHealth(ok=True, latency_ms=1.0)


def _engine(adapter, rows=None, platform="platform-default"):
    return EmbeddingService(_reg(rows or ROWS), lambda row: adapter,
                            platform_default=platform)


def test_engine_prefix_batch_normalize():
    import asyncio
    adapter = _FakeAdapter()
    rows = [{"model_key": "platform-default", "dimensions": 4,
             "query_prefix": "query: ", "doc_prefix": "passage: ",
             "modalities": ["text"], "is_active": True, "normalize": True}]
    engine = _engine(adapter, rows)
    big = [f"t{i}" for i in range(130)]  # >128 forces 2 batches
    result = asyncio.run(engine.embed_texts(big, kind="query"))
    assert result.model_key == "platform-default" and result.dimensions == 4
    assert len(adapter.calls) == 2 and len(result.embeddings) == 130
    assert all(t.startswith("query: ") for batch in adapter.calls for t in batch)
    for vec in result.embeddings:  # L2-normalized
        assert math.isclose(sum(v * v for v in vec), 1.0)


def test_engine_dims_mismatch_is_server_bug():
    import asyncio
    engine = _engine(_FakeAdapter(dims=8))
    with pytest.raises(EmbeddingDimensionError):
        asyncio.run(engine.embed_texts(["a"]))


# --- 3.4 Qwen3-VL-Embedding-2B default: registry seed contract ---

def test_qwen_seed_contract_and_unverified_status():
    seed = qwen3_vl_embedding_seed()
    assert seed["model_key"] == QWEN_KEY == "qwen3-vl-embedding-2b"
    assert seed["is_active"] is False  # never served until verified
    assert seed["dimensions"] is None  # UNVERIFIED: no invented dims
    assert seed["supports_multimodal_embeddings"] is False
    status = verification_status()
    assert status["verified"] is False and "UNVERIFIED" in status["note"]


# --- internal API: auth, models, health, readiness ---

def _app(rows=None, token="secret"):
    fake = _FakeAdapter()

    def factory(row: EmbeddingModelInfo):
        assert row.dimensions == 4
        return fake

    seed_rows = rows if rows is not None else [
        {"model_key": "platform-default", "dimensions": 4, "modalities": ["text"],
         "is_active": True}]
    app = create_embd_app(rows=seed_rows, token=token,
                           platform_default="platform-default",
                           adapter_factory=factory)
    app.state.fake = fake
    return app


def _auth(token="secret"):
    return {"Authorization": f"Bearer {token}"}


def test_internal_auth_denial():
    client = TestClient(_app())
    assert client.post("/v1/embed", json={"model_key": "x", "inputs": ["a"]}).status_code == 401
    assert client.get("/v1/models").status_code == 401
    assert client.post("/v1/embed", json={"model_key": "x", "inputs": ["a"]},
                       headers=_auth("wrong")).status_code == 401


def test_health_ready_open_models_gated():
    client = TestClient(_app())
    # Unauthenticated probes see liveness only — never inventory.
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/v1/health").json() == {"status": "ok"}
    # Ready registry: unauth verdict 200 without model_keys/detail.
    assert client.get("/ready").json() == {"ready": True}
    assert client.get("/v1/ready").json() == {"ready": True}
    # Bearer-gated callers see the full inventory/readiness.
    assert client.get("/health", headers=_auth()).json() == {
        "status": "ok", "model_keys": ["platform-default"]}
    assert client.get("/ready", headers=_auth()).status_code == 200
    client2 = TestClient(_app(rows=[]))
    # Not ready: 503 regardless of auth, unauth body hides inventory.
    assert client2.get("/ready").status_code == 503
    assert client2.get("/ready").json() == {"ready": False}
    assert client2.get("/ready", headers=_auth()).status_code == 503
    assert client2.get("/v1/models", headers=_auth()).json() == []


def test_embed_roundtrip_and_404_contract():
    client = TestClient(_app())
    r = client.post("/v1/embed",
                    json={"model_key": "platform-default",
                          "inputs": ["hello"], "kind": "query"},
                    headers=_auth())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model_key"] == "platform-default" and body["dimensions"] == 4
    assert len(body["embeddings"]) == 1
    r2 = client.post("/v1/embed",
                     json={"model_key": "ghost", "inputs": ["hello"]},
                     headers=_auth())
    assert r2.status_code == 404  # unknown key: MODEL_NOT_FOUND, never fallback


def test_embed_validation_rejections():
    client = TestClient(_app())
    over = {"model_key": "platform-default",
            "inputs": [f"t{i}" for i in range(129)], "kind": "document"}
    assert client.post("/v1/embed", json=over, headers=_auth()).status_code == 422
    empty = {"model_key": "platform-default", "inputs": [], "kind": "document"}
    assert client.post("/v1/embed", json=empty, headers=_auth()).status_code == 422


@pytest.mark.skip(reason="BLOCKED: no live embedding model access in this "
                         "environment — real-inference test NOT_RUN, never fabricated.")
def test_live_embedding_inference_blocked():
    raise AssertionError("must stay skipped without model access")


def test_no_platform_default_fails_closed_never_hardcoded():
    """No EMBD_PLATFORM_DEFAULT and no explicit key: no qwen fallback."""
    import os

    os.environ.pop("EMBD_PLATFORM_DEFAULT", None)
    app = create_embd_app(rows=[{"model_key": "some-model", "dimensions": 4,
                                 "modalities": ["text"], "is_active": True}],
                          token="secret")  # no platform_default passed
    assert app.state.engine._platform_default is None
    from embd.engine.resolution import resolve_embedding_model
    with pytest.raises(EmbeddingModelUnavailableError, match="no servable model"):
        resolve_embedding_model(app.state.registry, platform_default=None)
