"""Session-authed embedding probe: POST /api/v1/embedding-models/{key}/test.

Isolated DB (TOLLMS_TEST_DB) + Valkey DB; adapter is faked, never live.
"""

from tollms.models.embedding_models import EmbeddingModel


def _row(db, key="e5-test", **kw):
    kw.setdefault("modalities", ["text"])
    db.add(EmbeddingModel(model_key=key, provider="local", dimensions=4,
                          status="active", **kw))
    db.commit()


class _FakeAdapter:
    async def embed_batch(self, inputs, *, model, kind="document", max_batch=128):
        return [[0.25] * 4 for _ in inputs]

    def require_flavor(self, modality):
        return None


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
    monkeypatch.setattr("tollms.api.embd.service.default_adapter_factory",
                        lambda row: _FakeAdapter())
    r = client.post("/api/v1/embedding-models/e5-test/test", json={"text": "hi"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dims"] == 4 and body["model_key"] == "e5-test"
    assert isinstance(body["latency_ms"], (int, float))
    assert "embeddings" not in body and "deployment_ref" not in body
