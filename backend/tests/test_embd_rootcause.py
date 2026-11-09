"""Root-cause regression: readiness reflects live adapter health (R1).

Hermetic: TestClient only, no network/DB/secrets. Dead adapter (connection
refused) must make /ready 503 (never 200-ok) while /health stays open
liveness; embed then fail-closes 502. Healthy adapter stays 200.
"""
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_EMBD_SRC = str(_REPO / "embd" / "src")
if _EMBD_SRC not in sys.path:
    sys.path.insert(0, _EMBD_SRC)

from fastapi.testclient import TestClient

from embd.api.app import create_embd_app
from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter


def _rows():
    return [{"model_key": "nomic-embed-text:latest", "provider": "external",
             "dimensions": 768, "metric": "cosine", "modalities": ["text"],
             "version": "1", "is_active": True}]


def _auth():
    return {"Authorization": "Bearer t"}


def test_ready_false_when_adapter_dead_embed_fail_closed():
    def factory(row):
        return OpenAICompatibleEmbeddingAdapter(
            base_url="http://127.0.0.1:9", timeout=1.0)

    app = create_embd_app(rows=_rows(), token="t",
                          platform_default="nomic-embed-text:latest",
                          adapter_factory=factory)
    c = TestClient(app)
    # Unauth verdict only, no inventory leak.
    r = c.get("/ready")
    assert r.status_code == 503, r.text
    assert r.json() == {"ready": False}
    # Authed carries keys + actionable detail, never secrets.
    r = c.get("/ready", headers=_auth())
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["ready"] is False and body["model_keys"] == ["nomic-embed-text:latest"]
    assert "adapter unreachable" in body["detail"]
    assert "127.0.0.1" not in body["detail"]
    # Liveness stays open; embed fail-closes (never 200/vectors).
    assert c.get("/health").json() == {"status": "ok"}
    r = c.post("/v1/embed",
               json={"model_key": "nomic-embed-text:latest", "inputs": ["hi"]},
               headers=_auth())
    assert r.status_code == 502, r.text
    print("\nVERIFIED R1: dead adapter -> /ready 503 + embed 502 (shared service untouched)")


def test_ready_true_when_adapter_healthy():
    from embd.engine.adapters import AdapterHealth

    class _Healthy(OpenAICompatibleEmbeddingAdapter):
        async def embed(self, inputs, *, model, kind="document"):
            return [[1.0] * 768 for _ in inputs]

        async def health(self):
            return AdapterHealth(ok=True, latency_ms=1.0)

    app = create_embd_app(rows=_rows(), token="t",
                          platform_default="nomic-embed-text:latest",
                          adapter_factory=lambda row: _Healthy(base_url="http://fake"))
    c = TestClient(app)
    assert c.get("/ready").json() == {"ready": True}
    r = c.get("/ready", headers=_auth())
    assert r.status_code == 200 and r.json()["ready"] is True
    r = c.post("/v1/embed",
               json={"model_key": "nomic-embed-text:latest", "inputs": ["hi"]},
               headers=_auth())
    assert r.status_code == 200 and r.json()["dimensions"] == 768
    print("\nVERIFIED R1b: healthy adapter -> /ready 200 + embed 200")
