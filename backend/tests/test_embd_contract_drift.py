"""Contract drift guard: backend wire bodies == embd schemas (hermetic).

Fails loudly on future drift in either direction. Source of truth:
- embd: embd/src/embd/api/schemas.py :: EmbeddingsIn / BenchmarkIn
- backend: backend/src/tollms/services/embeddings/client.py ::
  EmbdClient.embed_texts / EmbdClient.admin_benchmark

No network, no weights, no DB rows (conftest DB fixtures still init the
isolated test DB, but no live embd/Qdrant touched). MockTransport captures
the exact JSON bodies the backend would send on the wire.
"""
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_EMBD_SRC = str(_REPO / "embd" / "src")
if _EMBD_SRC not in sys.path:
    sys.path.insert(0, _EMBD_SRC)

import pytest

embd_schemas = pytest.importorskip(
    "embd.api.schemas",
    reason="embd package not importable (needs repo-root seam)")

from tollms.services.embeddings.client import EmbdClient  # noqa: E402
import httpx  # noqa: E402
import asyncio  # noqa: E402


def _capture_client(captured: dict):
    async def handler(request: httpx.Request) -> httpx.Response:
        import json as _json
        captured["body"] = _json.loads(request.content.decode())
        return httpx.Response(200, json={
            "model": "x", "revision": "r", "dimensions": 2,
            "embeddings": [[0.6, 0.8]], "usage": {}, "request_id": "",
            "took_ms": 0.0})
    return EmbdClient(base_url="http://embd:8002", token="t",
                      transport=httpx.MockTransport(handler))


def test_backend_embeddings_body_matches_embd_schema():
    captured: dict = {}
    out = asyncio.run(
        _capture_client(captured).embed_texts("BAAI/bge-small-en-v1.5",
                                              ["hello"], kind="document"))
    assert out["dimensions"] == 2
    # Backend payload keys must equal embd EmbeddingsIn fields exactly.
    assert set(captured["body"]) == set(
        embd_schemas.EmbeddingsIn.model_fields), captured["body"]
    print(f"\nVERIFIED DRIFT-1: embed_texts keys {sorted(captured['body'])} "
          f"== EmbeddingsIn {sorted(embd_schemas.EmbeddingsIn.model_fields)}")


def test_backend_benchmark_body_matches_embd_schema():
    captured: dict = {}
    async def bench_handler(request: httpx.Request) -> httpx.Response:
        import json as _json
        captured["body"] = _json.loads(request.content.decode())
        return httpx.Response(200, json={"ok": True})
    client = EmbdClient(base_url="http://embd:8002", token="t",
                        transport=httpx.MockTransport(bench_handler))
    asyncio.run(client.admin_benchmark({"texts": ["hello", "world"]}))
    assert set(captured["body"]) == set(
        embd_schemas.BenchmarkIn.model_fields), captured["body"]
    print(f"\nVERIFIED DRIFT-2: benchmark keys {sorted(captured['body'])} "
          f"== BenchmarkIn {sorted(embd_schemas.BenchmarkIn.model_fields)}")
