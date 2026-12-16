"""Session-authed embedding probe: POST /api/v1/embedding-models/{key}/test.

Isolated DB (TOLLMS_TEST_DB) + Valkey DB; adapter is faked, never live.
"""

import uuid

from tollms.models.embedding_models import EmbeddingModel


def _row(db, key="e5-test", **kw):
    kw.setdefault("modalities", ["text"])
    db.add(EmbeddingModel(model_key=key, provider="local", dimensions=4,
                          status="active", **kw))
    db.commit()


class _FakeClient:
    """Fake EmbdClient: same wire shape as POST /v1/embed (no live calls)."""

    def __init__(self, *args, **kwargs):
        pass

    async def embed_texts(self, model, inputs, kind="document"):
        return {"embeddings": [[0.25] * 4 for _ in inputs],
                "dimensions": 4, "model": model, "tokens": 0}

    async def embed(self, model_key, inputs, kind="document"):
        return await self.embed_texts(model_key, inputs, kind=kind)


def test_probe_requires_session(client):
    client.cookies.clear()
    r = client.post("/api/v1/embedding-models/any/test", json={"text": "hi"})
    assert r.status_code == 401, r.text


def test_probe_unknown_key_404(client, db, user_factory):
    user_factory()
    r = client.post("/api/v1/embedding-models/ghost/test", json={"text": "hi"})
    assert r.status_code == 404, r.text


def test_probe_non_embedding_model_422(client, db, user_factory):
    user_factory()
    _row(db, key="img-only", modalities=["image"])
    r = client.post("/api/v1/embedding-models/img-only/test", json={"text": "hi"})
    assert r.status_code == 422, r.text


def test_probe_happy_path_returns_dims_only(client, db, user_factory, monkeypatch):
    user_factory()
    _row(db, key="e5-test")
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient", _FakeClient)
    r = client.post("/api/v1/embedding-models/e5-test/test", json={"text": "hi"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dims"] == 4 and body["model_key"] == "e5-test"
    assert isinstance(body["latency_ms"], (int, float))
    assert "embeddings" not in body and "deployment_ref" not in body


def _uid_of(client) -> "uuid.UUID":
    import uuid as _uuid

    return _uuid.UUID(client.get("/auth/me").json()["id"])


def test_probe_throttle_429(client, db, user_factory, monkeypatch):
    """H4: per-user probe throttle (30/min) -> 429 past the cap."""
    user_factory()
    _row(db, key="e5-test")
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient", _FakeClient)
    for _ in range(30):
        r = client.post("/api/v1/embedding-models/e5-test/test", json={"text": "hi"})
        assert r.status_code == 200, r.text
    assert client.post("/api/v1/embedding-models/e5-test/test",
                       json={"text": "hi"}).status_code == 429


def test_probe_pool_breach_403(client, db, user_factory, monkeypatch):
    """H4: breached user pool-cap denies the unbilled probe (403)."""
    from decimal import Decimal as _Decimal

    from tollms.models.budgets import BudgetPool

    user = user_factory()
    import uuid as _uuid

    uid = _uuid.UUID(user["id"])
    _row(db, key="e5-test")
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient", _FakeClient)
    db.add(BudgetPool(scope_type="user", scope_id=uid, window="rolling",
                      limit_usd=_Decimal("0.01"), notify_at_pct=80))
    db.commit()
    # Direct open-hold seed: canonical reserve would itself reject this
    # over-limit hold at creation (pool checked inside reserve).
    from datetime import datetime, timedelta, timezone

    from tollms.models.budgets import BudgetHold

    db.add(BudgetHold(
        scope_type="user", scope_id=uid, user_id=uid, amount_micros=1_000_000,
        request_id="e5-pool-seed", status="held",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    db.commit()
    r = client.post("/api/v1/embedding-models/e5-test/test", json={"text": "hi"})
    assert r.status_code == 403, r.text


def test_probe_pool_lookup_failure_503(client, db, user_factory, monkeypatch):
    """H4: unreadable pool position fails closed (503), never free embeds."""
    user_factory()
    _row(db, key="e5-test")
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient", _FakeClient)

    def _boom(*args, **kwargs):
        raise RuntimeError("pool store down")

    monkeypatch.setattr("tollms.services.budgets.pools.matching_pools", _boom)
    r = client.post("/api/v1/embedding-models/e5-test/test", json={"text": "hi"})
    assert r.status_code == 503, r.text


def test_probe_malformed_shape_maps_to_generic_503(client, db, user_factory,
                                                   monkeypatch):
    """Malformed embd payload: generic 503, never KeyError 500, no body leak."""
    from tollms.services.embeddings.errors import EmbeddingModelUnavailableError

    user_factory()
    _row(db, key="e5-test")

    class _MalformedClient:
        async def embed_texts(self, model, inputs, kind="document"):
            raise EmbeddingModelUnavailableError("embedding service unavailable")

        async def embed(self, model_key, inputs, kind="document"):
            return await self.embed_texts(model_key, inputs, kind=kind)

    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _MalformedClient)
    r = client.post("/api/v1/embedding-models/e5-test/test",
                    json={"text": "hi"})
    assert r.status_code == 503, r.text
    assert "unavailable" in r.text.lower()


def test_probe_dims_mismatch_maps_to_generic_503(client, db, user_factory,
                                                 monkeypatch):
    """Registry dims mismatch: generic MODEL_UNAVAILABLE, detail in logs only."""
    user_factory()
    _row(db, key="e5-test")

    class _MismatchClient:
        async def embed_texts(self, model, inputs, kind="document"):
            return {"embeddings": [[0.1] * 7 for _ in inputs],
                    "dimensions": 7, "model": model, "tokens": 0}

        async def embed(self, model_key, inputs, kind="document"):
            return await self.embed_texts(model_key, inputs, kind=kind)

    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient",
                        _MismatchClient)
    r = client.post("/api/v1/embedding-models/e5-test/test",
                    json={"text": "hi"})
    assert r.status_code == 503, r.text
    assert "!= " not in r.text and "registry dims" not in r.text


def test_embd_client_malformed_wire_is_503_never_keyerror(monkeypatch):
    """Wire-shape validation: missing/non-list embeddings or non-int dims
    map to EmbeddingModelUnavailableError (503), never KeyError 500."""
    import asyncio

    import httpx

    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.embeddings.errors import EmbeddingModelUnavailableError

    async def _run(payload):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        client = EmbdClient(transport=httpx.MockTransport(handler))
        return await client.embed("m", ["hi"])

    for bad in ({"nope": 1},
                {"embeddings": "flat", "dimensions": 4},
                {"embeddings": [], "dimensions": 4},
                {"embeddings": [[[1.0]]], "dimensions": 4},
                {"embeddings": [[0.1]], "dimensions": "4"}):
        try:
            asyncio.run(_run(bad))
        except EmbeddingModelUnavailableError:
            continue
        raise AssertionError(f"malformed shape accepted: {bad!r}")
