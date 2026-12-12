"""Platform-admin embedding-service management + RC-4 batching (hermetic).

Isolated DB (TOLLMS_TEST_DB) + Valkey DB; embd is faked (MockTransport /
monkeypatched EmbdClient), never live. Covers: the /v1/embeddings client
path, batched indexing (32/post, per-chunk partial failure, no misalignment,
dual-write per space), 384/2048/768 space isolation, and the mgmt API
(auth gates, status pins, config plan, switch with config preservation).
"""

import asyncio
import uuid as _uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from tollms.models.embedding_models import EmbeddingModel
from tollms.models.user import PlatformRole, User
from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.errors import EmbeddingModelNotFoundError
from tollms.services.kb import chunking as C
from tollms.services.kb import indexing as X
from tollms.services.kb.qdrant_store import (
    InMemoryQdrantStore,
    check_space,
)


# ---------------------------------------------------------------- client wire


def _transport(handler):
    return httpx.MockTransport(handler)


def test_embed_texts_posts_embeddings_with_kind():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        import json as _json
        seen["body"] = _json.loads(request.content.decode())
        return httpx.Response(200, json={
            "model": "BAAI/bge-small-en-v1.5", "revision": "r1",
            "dimensions": 384, "embeddings": [[0.1] * 384],
            "request_id": "x", "took_ms": 3})

    async def go(kind):
        client = EmbdClient(base_url="http://embd:8002",
                            transport=_transport(handler))
        return await client.embed_texts("BAAI/bge-small-en-v1.5", ["hi"],
                                        kind=kind)

    out = asyncio.run(go("query"))
    assert seen["path"] == "/v1/embeddings"
    assert seen["body"] == {"model": "BAAI/bge-small-en-v1.5",
                            "input": ["hi"], "kind": "query"}
    assert out["dimensions"] == 384 and len(out["embeddings"][0]) == 384
    asyncio.run(go("document"))
    assert seen["body"]["kind"] == "document"


def test_embed_delegates_to_embeddings_path():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json={
            "model": "m", "dimensions": 4, "embeddings": [[0.1] * 4]})

    async def go():
        client = EmbdClient(base_url="http://embd:8002",
                            transport=_transport(handler))
        return await client.embed("m", ["hi"], kind="document")

    out = asyncio.run(go())
    assert seen["path"] == "/v1/embeddings"
    assert out["dimensions"] == 4


def test_client_status_models_admin_paths():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.path] = request.method
        if request.url.path == "/v1/status":
            return httpx.Response(200, json={
                "model_id": "BAAI/bge-small-en-v1.5", "revision": "r1",
                "dimensions": 384, "lifecycle": "active"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=[{"model_id": "m"}])
        return httpx.Response(200, json={"ok": True})

    async def go():
        client = EmbdClient(base_url="http://embd:8002",
                            transport=_transport(handler), token="s3cret")
        assert (await client.get_status())["dimensions"] == 384
        assert await client.list_models() == [{"model_id": "m"}]
        assert await client.models() == [{"model_id": "m"}]
        assert await client.admin_download("m") == {"ok": True}
        assert await client.admin_downloads() == {"ok": True}
        assert await client.admin_switch("m") == {"ok": True}
        assert await client.admin_benchmark({}) == {"ok": True}

    asyncio.run(go())
    assert seen == {"/v1/status": "GET", "/v1/models": "GET",
                    "/v1/admin/download": "POST",
                    "/v1/admin/downloads": "GET",
                    "/v1/admin/switch": "POST",
                    "/v1/admin/benchmark": "POST"}


def test_client_taxonomy_preserved():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/embeddings":
            return httpx.Response(404)
        return httpx.Response(200, json={"nope": True})

    async def go():
        client = EmbdClient(base_url="http://embd:8002",
                            transport=_transport(handler))
        with pytest.raises(EmbeddingModelNotFoundError):
            await client.embed_texts("ghost", ["hi"])
        # Status shape is validated by the caller (service _active_view),
        # never by transport: the raw payload passes through.
        assert await client.get_status() == {"nope": True}

    asyncio.run(go())


def test_service_rejects_malformed_status():
    from tollms.api.embedding_service import service as mgmt_service
    from tollms.core.exceptions import ServiceUnavailableError
    with pytest.raises(ServiceUnavailableError):
        mgmt_service._active_view({"nope": True})


# ---------------------------------------------------------------- RC-4 batching


def _chunks(n, start=0):
    return [C.Chunk(chunk_no=start + i,
                    chars=f"chunk text number {start + i} with filler words",
                    token_count=8, metadata_={}) for i in range(n)]


def test_index_batches_32_per_post_in_order():
    model = SimpleNamespace(model_key="bge", dimensions=4, metric="cosine")
    calls: list[int] = []

    async def embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return [[float(len(t))] * 4 for t in texts]

    async def go():
        return await X.index_chunks(
            _chunks(40), model=model, doc_id="d", kb_id="kb",
            tenant={"user_id": "u", "org_id": ""}, embed=embed,
            store=InMemoryQdrantStore(), mappings=X.InMemoryMappingStore())

    rep = asyncio.run(go())
    assert calls == [32, 8]
    assert (rep.indexed, rep.failed, rep.skipped) == (40, 0, 0)
    assert [o.chunk_no for o in rep.outcomes] == list(range(40))
    assert all(o.point_id for o in rep.outcomes)


def test_index_batch_failure_marks_each_chunk_never_misaligned():
    model = SimpleNamespace(model_key="bge", dimensions=4, metric="cosine")

    async def embed(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embd exploded")

    async def go():
        return await X.index_chunks(
            _chunks(3), model=model, doc_id="d", kb_id="kb",
            tenant={"user_id": "u", "org_id": ""}, embed=embed,
            store=InMemoryQdrantStore(), mappings=X.InMemoryMappingStore())

    rep = asyncio.run(go())
    assert (rep.indexed, rep.failed) == (0, 3)
    assert {o.chunk_no for o in rep.outcomes} == {0, 1, 2}
    assert all("embd exploded" in o.error for o in rep.outcomes)
    with pytest.raises(Exception):
        rep.raise_on_total_failure()


def test_index_misaligned_batch_fails_explicitly():
    model = SimpleNamespace(model_key="bge", dimensions=4, metric="cosine")

    async def embed(texts: list[str]) -> list[list[float]]:
        return [[0.1] * 4]  # one vector for N texts: never shifted

    async def go():
        return await X.index_chunks(
            _chunks(2), model=model, doc_id="d", kb_id="kb",
            tenant={"user_id": "u", "org_id": ""}, embed=embed,
            store=InMemoryQdrantStore(), mappings=X.InMemoryMappingStore())

    rep = asyncio.run(go())
    assert (rep.indexed, rep.failed) == (0, 2)
    assert all("misaligned" in o.error for o in rep.outcomes)


def test_index_dual_write_batched_per_space():
    model = SimpleNamespace(model_key="old", dimensions=4, metric="cosine")
    target = SimpleNamespace(model_key="new", dimensions=8, metric="cosine")
    calls: list[int] = []

    async def embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        dims = 4 if len(calls) == 1 else 8
        return [[0.2] * dims for _ in texts]

    async def go():
        mappings = X.InMemoryMappingStore()
        rep = await X.index_chunks(
            _chunks(3), model=model, doc_id="d", kb_id="kb",
            tenant={"user_id": "u", "org_id": ""}, embed=embed,
            store=InMemoryQdrantStore(), mappings=mappings,
            target_model=target)
        return rep, mappings

    rep, mappings = asyncio.run(go())
    assert calls == [3, 3]  # once per space, batched per space
    assert (rep.indexed, rep.failed) == (3, 0)
    assert sum(1 for (c, m) in mappings.rows
               if m == "old") == 3
    assert sum(1 for (c, m) in mappings.rows
               if m == "new") == 3


def test_384_2048_768_spaces_isolated():
    bge = SimpleNamespace(model_key="bge-small-en-v1.5", dimensions=384,
                          metric="cosine")
    qwen = SimpleNamespace(model_key="qwen3-vl-embedding-2b", dimensions=2048,
                           metric="cosine")
    nomic = SimpleNamespace(model_key="nomic-embed-text", dimensions=768,
                            metric="cosine")
    store = InMemoryQdrantStore()
    c384 = store.ensure_collection(bge)
    c2048 = store.ensure_collection(qwen)
    c768 = store.ensure_collection(nomic)
    assert store._spaces[c384][0] == 384
    for coll, mod, wrong in ((c384, bge, [0.1] * 2048),
                             (c2048, qwen, [0.1] * 384),
                             (c768, nomic, [0.1] * 2048),
                             (c384, bge, [0.1] * 768)):
        with pytest.raises(Exception):
            check_space(coll, mod, wrong)
    with pytest.raises(Exception):
        asyncio.run(store.upsert(c384, [{
            "id": "p", "vector": [0.1] * 2048, "payload": {
                "org_id": "", "user_id": "u", "kb_id": "k", "doc_id": "d",
                "chunk_id": "c",
                "embedding_model_id": "bge-small-en-v1.5"}}]))


# ---------------------------------------------------------------- mgmt API


QWEN = "qwen3-vl-embedding-2b"
BGE = "bge-small-en-v1.5"
BGE_ID = "BAAI/bge-small-en-v1.5"


class _FakeEmbd:
    status: dict = {}
    catalog: list = []
    switched: dict | None = None
    probe_dims: int | None = None
    fail_switch: bool = False

    def __init__(self, *args, **kwargs):
        pass

    async def get_status(self):
        return dict(_FakeEmbd.status)

    async def list_models(self):
        return [dict(e) for e in _FakeEmbd.catalog]

    models = list_models

    async def embed_texts(self, model, inputs, kind="document"):
        dims = (_FakeEmbd.probe_dims if _FakeEmbd.probe_dims is not None
                else _FakeEmbd.status["dimensions"])
        return {"model": model, "dimensions": dims,
                "embeddings": [[0.1] * dims for _ in inputs]}

    async def embed(self, model_key, inputs, kind="document"):
        return await self.embed_texts(model_key, inputs, kind=kind)

    async def admin_download(self, model_id, revision=None):
        return {"model_id": model_id, "revision": revision, "state": "queued"}

    async def admin_downloads(self):
        return {"jobs": []}

    async def admin_switch(self, model_id, revision=None):
        if _FakeEmbd.fail_switch:
            from tollms.services.embeddings.errors import (
                EmbeddingModelUnavailableError)
            raise EmbeddingModelUnavailableError("switch failed")
        _FakeEmbd.switched = {"model_id": model_id, "revision": revision}
        entry = next((e for e in _FakeEmbd.catalog
                      if e["model_id"] == model_id), None)
        _FakeEmbd.status = {"model_id": model_id,
                            "revision": revision or (entry or {}).get("revision"),
                            "dimensions": (entry or {}).get("dims", 384),
                            "lifecycle": "active"}
        return dict(_FakeEmbd.switched, applied=True)

    async def admin_benchmark(self, payload):
        return {"payload": payload, "took_ms": 1}


def _reset_fake():
    _FakeEmbd.status = {"model_id": QWEN, "revision": "q1",
                        "dimensions": 2048, "lifecycle": "active"}
    _FakeEmbd.catalog = [
        {"model_id": QWEN, "revision": "q1", "dims": 2048,
         "downloaded": True,
         "capabilities": {"text_embedding": True}},
        {"model_id": BGE_ID, "revision": "r1", "dims": 384,
         "downloaded": True,
         "capabilities": {"text_embedding": True}},
    ]
    _FakeEmbd.switched = None
    _FakeEmbd.probe_dims = None
    _FakeEmbd.fail_switch = False


def _admin_user(client, db, user_factory, email="admin@tollma.ai"):
    user = user_factory(email=email)
    row = db.get(User, _uuid.UUID(user["id"]))
    row.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    return user


def _row(db, key, dims, **kw):
    kw.setdefault("modalities", ["text"])
    db.add(EmbeddingModel(model_key=key, provider="local", dimensions=dims,
                          status="active", **kw))
    db.commit()


def _kb(client, model_id, name):
    r = client.post("/api/v1/kb", json={"name": name,
                                        "embedding_model_id": model_id})
    assert r.status_code == 201, r.text
    return r.json()


def test_mgmt_requires_admin(client, db, user_factory, monkeypatch):
    _reset_fake()
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    user_factory()
    r = client.get("/api/v1/embedding-service/status")
    assert r.status_code == 403, r.text
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": "x"})
    assert r.status_code == 403, r.text
    r = client.post("/api/v1/embedding-service/switch",
                    json={"model_id": "x"})
    assert r.status_code == 403, r.text
    client.cookies.clear()
    assert client.get("/api/v1/embedding-service/status").status_code == 401


def test_mgmt_status_pins_and_no_token_leak(client, db, user_factory,
                                            monkeypatch):
    _reset_fake()
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin = _admin_user(client, db, user_factory)
    _row(db, QWEN, 2048)
    qwen_id = db.scalar(select(EmbeddingModel.id).where(
        EmbeddingModel.model_key == QWEN))
    _row(db, BGE, 384)
    _kb(client, str(qwen_id), "kb-q")
    r = client.get("/api/v1/embedding-service/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["embd"]["dimensions"] == 2048
    assert body["active_model"]["model_id"] == QWEN
    assert body["platform_default"]
    pins = {p["model_key"]: p for p in body["kb_pins"]}
    assert pins[QWEN]["kb_count"] == 1 and pins[QWEN]["dimensions"] == 2048
    assert "kb_chunks__qwen3-vl-embedding-2b" in pins[QWEN]["collections"]
    assert "INTERNAL_EMBED_TOKEN" not in r.text
    assert "HF_TOKEN" not in r.text and "Bearer" not in r.text


def test_mgmt_config_plan_validates_allowlist(client, db, user_factory,
                                              monkeypatch):
    _reset_fake()
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    _row(db, QWEN, 2048)
    qwen_id = db.scalar(select(EmbeddingModel.id).where(
        EmbeddingModel.model_key == QWEN))
    _kb(client, str(qwen_id), "kb-q")
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": "ghost-model"})
    assert r.status_code == 404, r.text
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": BGE_ID})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["applied"] is False
    assert plan["dimensions"] == 384 and plan["dimensions_changed"] is True
    assert plan["re_embedding_needed"] is True
    assert "kb_chunks__qwen3-vl-embedding-2b" in plan["affected_collections"]
    assert "kb_chunks__baai-bge-small-en-v1.5" in plan["affected_collections"]
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": QWEN})
    assert r.status_code == 200, r.text
    assert r.json()["re_embedding_needed"] is False
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": BGE_ID, "device": "  "})
    assert r.status_code == 422, r.text


def test_mgmt_switch_applies_records_registry(client, db, user_factory,
                                               monkeypatch):
    _reset_fake()
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    _row(db, QWEN, 2048)
    r = client.post("/api/v1/embedding-service/switch",
                    json={"model_id": BGE_ID})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dimensions"] == 384 and _FakeEmbd.switched is not None
    row = db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == "baai-bge-small-en-v1.5"))
    assert row is not None and row.dimensions == 384 and row.status == "active"
    assert row.deployment_ref == BGE_ID


def test_mgmt_switch_failure_preserves_config(client, db, user_factory,
                                              monkeypatch):
    _reset_fake()
    _FakeEmbd.fail_switch = True
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    _row(db, QWEN, 2048)
    r = client.post("/api/v1/embedding-service/switch",
                    json={"model_id": BGE_ID})
    assert r.status_code == 503, r.text
    assert db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == "baai-bge-small-en-v1.5")) is None


def test_mgmt_switch_probe_mismatch_preserves_config(client, db, user_factory,
                                                     monkeypatch):
    _reset_fake()
    _FakeEmbd.probe_dims = 999
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    _row(db, QWEN, 2048)
    r = client.post("/api/v1/embedding-service/switch",
                    json={"model_id": BGE_ID})
    assert r.status_code == 503, r.text
    assert db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == "baai-bge-small-en-v1.5")) is None


def test_mgmt_download_benchmark_passthrough(client, db, user_factory,
                                             monkeypatch):
    _reset_fake()
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    r = client.post("/api/v1/embedding-service/download",
                    json={"model_id": BGE_ID})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["model_id"] == BGE_ID
    r = client.get("/api/v1/embedding-service/downloads")
    assert r.status_code == 200 and r.json()["result"] == {"jobs": []}
    r = client.post("/api/v1/embedding-service/benchmark",
                    json={"model_id": BGE_ID, "texts": ["hello"]})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["payload"]["texts"] == ["hello"]
    # legacy inputs alias still lands as {texts} on the wire
    r = client.post("/api/v1/embedding-service/benchmark",
                    json={"texts": ["hi"]})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["payload"] == {"texts": ["hi"]}
    assert "INTERNAL_EMBED_TOKEN" not in r.text


# ---------------------------------------------------------------- wire-contract regressions
# (seam defects proven live against the running stack, 2026-11-10)


def test_wire_payload_keys_match_embd_contract():
    """Backend POST body keys == embd EmbeddingsIn fields ({model,input,kind}).

    Guards the 422 seam: backend once sent plural ``inputs`` while embd
    requires singular ``input``.
    """
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json
        seen["body"] = _json.loads(request.content.decode())
        return httpx.Response(200, json={
            "model": "BAAI/bge-small-en-v1.5", "revision": "r1",
            "dimensions": 384, "embeddings": [[0.1] * 384]})

    async def go():
        client = EmbdClient(base_url="http://embd:8002",
                            transport=_transport(handler))
        await client.embed_texts("BAAI/bge-small-en-v1.5", ["hi"], kind="query")

    asyncio.run(go())
    assert set(seen["body"]) == {"model", "input", "kind"}
    assert seen["body"]["input"] == ["hi"]


def test_registry_deployment_ref_hits_wire(client, db, user_factory,
                                           monkeypatch):
    """Registry model_key (sanitized) never hits the embd wire: the raw
    deployment id in ``deployment_ref`` does — kb query/batch (direct) +
    session probe (HTTP, same wire assertion)."""
    from tollms.api.kb import service as kb_service

    user_factory()
    db.add(EmbeddingModel(
        model_key="baai-bge-small-en-v1.5", provider="local", dimensions=4,
        status="active", deployment_ref="BAAI/bge-small-en-v1.5",
        modalities=["text"]))
    db.commit()

    seen: dict = {}

    class _CaptureClient:
        def __init__(self, *a, **k):
            pass

        async def embed_texts(self, model, inputs, kind="document"):
            seen.setdefault("models", []).append(model)
            return {"model": model, "dimensions": 4,
                    "embeddings": [[0.25] * 4 for _ in inputs]}

        async def embed(self, model_key, inputs, kind="document"):
            return await self.embed_texts(model_key, inputs, kind=kind)

    monkeypatch.setattr(kb_service, "EmbdClient", _CaptureClient)
    # registry probe resolves EmbdClient lazily from the client module
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _CaptureClient)
    row = db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == "baai-bge-small-en-v1.5"))
    assert row is not None and row.deployment_ref == "BAAI/bge-small-en-v1.5"

    async def go():
        fn = kb_service._default_embed_query(row)
        assert await fn("hello") == [0.25] * 4
        fnb = kb_service._default_embed_batch(row)
        assert await fnb(["a", "b"]) == [[0.25] * 4] * 2

    asyncio.run(go())
    r = client.post("/api/v1/embedding-models/baai-bge-small-en-v1.5/test",
                    json={"text": "hi"})
    assert r.status_code == 200, r.text
    assert r.json()["dims"] == 4
    assert seen["models"], "no embd calls captured"
    assert set(seen["models"]) == {"BAAI/bge-small-en-v1.5"}, seen["models"]


def test_mgmt_models_route_proxies_catalog(client, db, user_factory,
                                           monkeypatch):
    """GET /models (platform-admin) proxies the embd catalog with live-or-hint
    dims for the frontend contract."""
    _reset_fake()
    _FakeEmbd.catalog = [
        {"model_id": "BAAI/bge-small-en-v1.5", "revision": "r1",
         "dimensions": None, "dimensions_hint": 384, "downloaded": False,
         "capabilities": ["text_embedding"]},
    ]
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    r = client.get("/api/v1/embedding-service/models")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == [{"model_id": "BAAI/bge-small-en-v1.5", "revision": "r1",
                     "dims": 384, "downloaded": False,
                     "capabilities": ["text_embedding"]}]
    client.cookies.clear()
    assert client.get("/api/v1/embedding-service/models").status_code == 401
    user_factory(email="plain@tollma.ai")
    assert client.get("/api/v1/embedding-service/models").status_code == 403


def test_plan_uses_catalog_hint_for_cold_target(client, db, user_factory,
                                               monkeypatch):
    """Never-activated targets plan with static hint dims (source
    catalog-hint); live validation stays on the switch path only."""
    _reset_fake()
    _FakeEmbd.catalog = [
        {"model_id": "Qwen/Qwen3-VL-Embedding-2B", "revision": "q9",
         "dimensions": None, "dimensions_hint": 2048, "downloaded": True,
         "capabilities": {"text_embedding": True}},
        {"model_id": "BAAI/bge-small-en-v1.5", "revision": "r1",
         "dimensions": 384, "downloaded": True,
         "capabilities": {"text_embedding": True}},
    ]
    _FakeEmbd.status = {"model_id": "BAAI/bge-small-en-v1.5",
                        "revision": "r1", "dimensions": 384,
                        "lifecycle": "active"}
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _FakeEmbd)
    _admin_user(client, db, user_factory)
    r = client.put("/api/v1/embedding-service/config",
                   json={"model_id": "Qwen/Qwen3-VL-Embedding-2B"})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["dimensions"] == 2048 and plan["dimensions_source"] == "catalog-hint"
    assert plan["re_embedding_needed"] is True


def test_revision_pattern_rejects_traversal(client, db, user_factory):
    """DownloadIn/SwitchIn revision must match ^[A-Za-z0-9._-]{1,64}$."""
    _admin_user(client, db, user_factory)
    for route in ("/api/v1/embedding-service/download",
                  "/api/v1/embedding-service/switch"):
        r = client.post(route, json={"model_id": "BAAI/bge-small-en-v1.5",
                                     "revision": "../../etc/passwd"})
        assert r.status_code == 422, (route, r.text)
        r = client.post(route, json={"model_id": "BAAI/bge-small-en-v1.5",
                                     "revision": "not a revision!"})
        assert r.status_code == 422, (route, r.text)
