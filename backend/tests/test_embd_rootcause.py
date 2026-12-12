"""Root-cause regression: readiness reflects the manager lifecycle (R1).

Hermetic: TestClient over a real ModelManager with stubbed download/runtime
(no weights, no network, no DB/secrets). A dead load path (download raises)
must leave /ready 503 (never 200-ok) while /health stays open liveness;
embed then fail-closes 502/503. A healthy stubbed load stays 200 with the
open verdict carrying {ready, lifecycle, last_validate_ts} and the authed
view adding the serving model inventory.
"""
import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_REPO = Path(__file__).resolve().parents[2]
_EMBD_SRC = str(_REPO / "embd" / "src")
if _EMBD_SRC not in sys.path:
    sys.path.insert(0, _EMBD_SRC)

embd_app_mod = pytest.importorskip(
    "embd.api.app",
    reason="embd package not importable (needs repo-root seam, host run)")
embd_cfg_mod = pytest.importorskip(
    "embd.engine.config",
    reason="embd package not importable (needs repo-root seam, host run)")
embd_manager_mod = pytest.importorskip(
    "embd.engine.manager",
    reason="embd package not importable (needs repo-root seam, host run)")
embd_dl_mod = pytest.importorskip(
    "embd.engine.downloader",
    reason="embd package not importable (needs repo-root seam, host run)")
from embd.engine.catalog import DEFAULT_MODEL_ID  # noqa: E402

create_embd_app = embd_app_mod.create_embd_app
EmbdConfig = embd_cfg_mod.EmbdConfig
ModelManager = embd_manager_mod.ModelManager

BGE = DEFAULT_MODEL_ID
BGE_REV = "test-rev"


def _config(tmp_path, **kw):
    base = dict(model_id=BGE, revision=BGE_REV, cache_dir=str(tmp_path),
                auto_download=False, auto_load=False)
    base.update(kw)
    return EmbdConfig(**base)


def _auth():
    return {"Authorization": "Bearer t"}


class _HealthyRuntime:
    context_length = 512

    async def embed(self, texts, kind="document"):
        return [[0.6, 0.8] for _ in texts]


def _stub_ready(monkeypatch, tmp_path):
    from embd.engine import downloader
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": BGE_REV, "bytes": 1})
    monkeypatch.setattr(downloader, "snapshot_path_for",
                        lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(downloader, "is_downloaded", lambda *a, **k: True)
    monkeypatch.setattr(downloader, "cache_bytes", lambda *a, **k: 1)
    monkeypatch.setattr(ModelManager, "_build_runtime",
                        lambda self, mid, rev, snap: ("st-text",
                                                      _HealthyRuntime()))
    manager = ModelManager(_config(tmp_path))
    assert asyncio.run(manager._load_active(BGE, BGE_REV)) is True
    return manager


def test_ready_false_when_load_dead_embed_fail_closed(monkeypatch, tmp_path):
    from embd.engine import downloader
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("snapshot_download: connection refused")))
    manager = ModelManager(_config(tmp_path, auto_download=True,
                                   auto_load=True))
    asyncio.run(manager.startup())
    assert manager.lifecycle == "FAILED" and not manager.ready

    app = create_embd_app(config=manager._config, token="t", manager=manager)
    c = TestClient(app)
    # Unauth verdict only: ready + lifecycle + ts, no inventory leak.
    r = c.get("/ready")
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["ready"] is False and body["lifecycle"] == "FAILED"
    assert "last_validate_ts" in body
    assert "model_id" not in body and "model_keys" not in body
    # Authed carries the serving inventory (none) + actionable detail,
    # never secrets.
    r = c.get("/ready", headers=_auth())
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["ready"] is False
    assert body["model_id"] is None and body["dimensions"] is None
    assert "127.0.0.1" not in body["detail"]
    assert "refused" in body["detail"] or "snapshot_download" in body["detail"]
    # Liveness stays open; embed fail-closes (never 200/vectors).
    assert c.get("/health").json() == {"status": "ok"}
    r = c.post("/v1/embeddings", json={"input": ["hi"]}, headers=_auth())
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    print("\nVERIFIED R1: dead load -> /ready 503 + embed 503 (shared service untouched)")


def test_ready_true_when_healthy(monkeypatch, tmp_path):
    manager = _stub_ready(monkeypatch, tmp_path)
    app = create_embd_app(config=manager._config, token="t", manager=manager)
    c = TestClient(app)
    r = c.get("/ready")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"ready": True, "lifecycle": "READY",
                    "last_validate_ts": body["last_validate_ts"]}
    assert isinstance(body["last_validate_ts"], float)
    r = c.get("/ready", headers=_auth())
    assert r.status_code == 200 and r.json()["ready"] is True
    assert r.json()["model_id"] == BGE
    r = c.post("/v1/embeddings", json={"input": ["hi"]}, headers=_auth())
    assert r.status_code == 200 and r.json()["dimensions"] == 2
    print("\nVERIFIED R1b: healthy load -> /ready 200 + embed 200")
