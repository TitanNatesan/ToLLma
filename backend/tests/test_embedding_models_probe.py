"""Session-authed embedding probe: POST /api/v1/embedding-models/{key}/test.

Isolated DB (TOLLMS_TEST_DB) + Valkey DB; adapter is faked, never live.
"""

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

    async def embed(self, model_key, inputs, kind="document"):
        return {"embeddings": [[0.25] * 4 for _ in inputs],
                "dimensions": 4, "model_key": model_key, "tokens": 0}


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
    from tollms.services.budgets import holds as holds_engine

    user = user_factory()
    import uuid as _uuid

    uid = _uuid.UUID(user["id"])
    _row(db, key="e5-test")
    monkeypatch.setattr("tollms.services.embeddings.client.EmbdClient", _FakeClient)
    db.add(BudgetPool(scope_type="user", scope_id=uid, window="rolling",
                      limit_usd=_Decimal("0.01"), notify_at_pct=80))
    db.commit()
    holds_engine.create_hold(
        db, scope_type="user", scope_id=uid, amount_usd=_Decimal("1.00"))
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
