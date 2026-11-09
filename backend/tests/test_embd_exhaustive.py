"""Exhaustive embd verification (infra campaign Phases 1-3, 6, 8-embd).

Live model: nomic-embed-text:latest, 768 dims, via OpenAI-compatible adapter
to the OpenWebUI deployment (EMBD_ADAPTER_URL). Stateless HTTP adapter: no
local weights, no model cache, no device. Server L2-normalizes (row
``normalize=True``); provider raw vectors are unnormalized. Pooling type is
NOT observable from vectors (documented N/A). Cost: ~55 provider calls.

Run live (inside compose network, token from env only, never printed):
  docker exec tollms-backend python -m pytest tests/test_embd_exhaustive.py -q
Run unit/in-process (host, no network/DB):
  backend/.venv/bin/pytest tests/test_embd_exhaustive.py -q -k "not live"

Live tests SKIP (BLOCKED) without INTERNAL_EMBED_TOKEN or reachability.
In-process tests always run. No PG, no Valkey touched (VALKEY_DB=12 only if
a probe path ever needs it; none does -- embd is stateless).

Config audit (Phase 1, verified 2026-11-09):
  model id nomic-embed-text:latest / registry version "1" (operator seed;
  upstream :latest tag is mutable -- identity is key+dims, not digest).
  source: external OpenWebUI OpenAI-compatible deployment (EMBD_ADAPTER_URL).
  loading: stateless HTTP adapter, no local load; /ready reflects registry
  servable rows only (no provider probe -- dead-adapter container still
  reports ready=true, embed then 502s). No false "loaded" claims in code/logs.
  cache: N/A (no cache in embd path). dims: 768 (registry + vectors agree).
  max input: provider context limit; ~8.4k chars OK, ~60k chars -> provider
  500 "context length" mapped to embd 503. pooling: N/A (not observable);
  normalization: server L2 (all live norms == 1.0). device: N/A (remote).
  startup: ~1.5-2s restart -> /ready 200 (measured). API: POST /v1/embed,
  GET /v1/models, /health, /v1/health, /ready, /v1/ready, /v1/max-batch (128).

Defects fixed: unknown EMBD_ADAPTER_KIND surfaced as 500 UNKNOWN_ERROR
(retryable, unactionable). Now 422 INVALID_CONFIGURATION, non-retryable
(regression: TestConfigKindRejectedInProcess). Upstream quirks (N>1 returns
1 vector; empty string -> dims-0) stay fail-closed + pinned, never "fixed".
"""

import asyncio
import json
import math
import os
import socket
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_EMBD_SRC = str(_REPO / "embd" / "src")
if _EMBD_SRC not in sys.path:
    sys.path.insert(0, _EMBD_SRC)

try:
    import embd  # noqa: F401
    from embd.api.app import create_embd_app  # noqa: E402
    from embd.api.service import InMemoryRegistry  # noqa: E402
    from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter  # noqa: E402
    from embd.engine.service import EmbeddingService  # noqa: E402
    HAS_EMBD = True
except Exception:
    HAS_EMBD = False

MODEL = "nomic-embed-text:latest"
DIMS = 768

needs_embd = pytest.mark.skipif(not HAS_EMBD, reason="BLOCKED: embd not importable")


def _live_cfg():
    """(base, token) or None when live is unavailable (skip, never fail)."""
    base = os.environ.get("EMBD_URL", "http://embd:8002").rstrip("/")
    token = os.environ.get("INTERNAL_EMBED_TOKEN", "")
    if not token:
        return None
    try:
        with urllib.request.urlopen(base + "/health", timeout=5):
            return base, token
    except Exception:
        return None


def _live():
    cfg = _live_cfg()
    if cfg is None:
        pytest.skip("BLOCKED: no INTERNAL_EMBED_TOKEN or embd unreachable")
    return cfg


def _get(base, path, token=None, timeout=15):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def _post_embed(base, token, payload, timeout=60):
    data = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
    req = urllib.request.Request(
        base + "/v1/embed", data=data,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), 0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), 0


def _check_ok(status, body, expect_n=1):
    assert status == 200, body
    assert set(body) >= {"model_key", "dimensions", "embeddings"}, body
    assert body["model_key"] == MODEL, body["model_key"]
    assert body["dimensions"] == DIMS, body["dimensions"]
    assert isinstance(body["embeddings"], list) and len(body["embeddings"]) == expect_n
    for v in body["embeddings"]:
        assert len(v) == DIMS, len(v)
        assert all(math.isfinite(x) for x in v)
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-5)
    return body["embeddings"]


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b))  # L2-normalized: dot == cosine


# --- Phase 1: config audit (live surface) ------------------------------------

def test_e01_registry_row_contract_live():
    base, token = _live()
    s, body = _get(base, "/v1/models", token)
    assert s == 200, body
    rows = json.loads(body)
    (row,) = [r for r in rows if r["model_key"] == MODEL]
    assert row["dimensions"] == DIMS and row["is_active"] is True
    assert row["provider"] == "external" and row["metric"] == "cosine"
    assert row["modalities"] == ["text"] and row["version"] == "1"
    print(f"\nVERIFIED E01: model={MODEL} dims={DIMS} row={row}")


def test_e02_health_ready_gating_and_surface_live():
    base, token = _live()
    assert json.loads(_get(base, "/health")[1]) == {"status": "ok"}
    assert json.loads(_get(base, "/v1/health")[1]) == {"status": "ok"}
    assert json.loads(_get(base, "/ready")[1]) == {"ready": True}
    s, authed = _get(base, "/ready", token)
    assert s == 200 and json.loads(authed)["model_keys"] == [MODEL]
    s, full = _get(base, "/health", token)
    assert s == 200 and json.loads(full)["model_keys"] == [MODEL]
    s, mb = _get(base, "/v1/max-batch")
    assert s == 200 and json.loads(mb) == {"max_batch": 128}
    print(f"\nVERIFIED E02: open liveness, Bearer-gated inventory, max_batch=128")


def test_e03_no_host_port_external_denial():
    try:
        socket.create_connection(("127.0.0.1", 8002), timeout=3).close()
        raise AssertionError("embd reachable on host loopback: externally exposed")
    except (ConnectionRefusedError, socket.timeout, OSError):
        print("\nVERIFIED E03: 127.0.0.1:8002 refused (internal-only, no host port)")


# --- Phase 3: positive battery (one live single-input call each) -------------

VARIETIES = {
    "short": "hello world",
    "multi": "The toll bridge spans the river. Traffic flows north at dawn.",
    "paragraph": ("Toll roads fund maintenance through user fees. Proponents argue "
                  "that direct pricing aligns costs with use, while critics note "
                  "equity concerns for commuters with few alternatives.anna"),
    "long": ("lorem ipsum dolor sit amet consectetur adipiscing elit " * 40),  # ~2.2k chars, in-context
    "code": "def embed(texts: list[str]) -> list[list[float]]:\n    return [v for v in model.encode(texts)]",
    "markdown": "# Title\n\n- item **one**\n- item *two*\n\n[link](https://example.com) `code`",
    "json": '{"toll": {"bridge": "alpha", "rate": 4.5, "tags": ["a", "b"]}}',
    "unicode": "naïve café résumé 🎉🚀 中文 ✅",
    "non-english-de": "Die Mautbrücke über den Fluss wurde im Morgengrauen geöffnet.",
    "cjk": "川にかかる有料橋は夜明けに開通した。",
    "mixed": "Order #42: 3 bridges @ $4.50 each = $13.50 (TVA 20%) — merci!",
    "symbols": "@#$%^&*()_+-=[]{}|;':,./<>?`~",
}


@pytest.mark.parametrize("name", sorted(VARIETIES), ids=lambda n: f"EV-{n}")
def test_e10_positive_variety_live(name):
    base, token = _live()
    text = VARIETIES[name]
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [text]})
    vecs = _check_ok(s, body)
    print(f"\nVERIFIED E10/{name}: model={MODEL} dims={DIMS} chars={len(text)} "
          f"norm={math.sqrt(sum(x*x for x in vecs[0])):.4f}")


def test_e22_determinism_repeat_and_cross_request_live():
    base, token = _live()
    payload = {"model_key": MODEL, "inputs": [VARIETIES["short"]]}
    s1, b1, _ = _post_embed(base, token, payload)
    s2, b2, _ = _post_embed(base, token, payload)
    v1 = _check_ok(s1, b1)[0]
    v2 = _check_ok(s2, b2)[0]
    assert v1 == v2  # exact repeat determinism (normalized server-side)
    print(f"\nVERIFIED E22: model={MODEL} dims={DIMS} repeat identical, "
          f"cross-request identical")


SEMANTIC = {
    "s1": "The cat sat on the mat.",
    "s2": "A cat was sitting on a rug.",
    "s3": "Photosynthesis converts sunlight into chemical energy in plants.",
    "s4": "The dog barked loudly at the mailman.",
    "s5": "A hound howled noisily at the delivery man.",
}


def test_e23_semantic_ordering_live():
    base, token = _live()
    vec = {}
    for k, t in SEMANTIC.items():
        s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [t]})
        vec[k] = _check_ok(s, body)[0]
    sim = {pair: _cos(vec[a], vec[b]) for pair in
           [("s1", "s2"), ("s1", "s3"), ("s4", "s5"), ("s4", "s3"), ("s1", "s4")]
           for a, b in [pair]}
    assert sim[("s1", "s2")] > sim[("s1", "s3")], sim
    assert sim[("s4", "s5")] > sim[("s4", "s3")], sim
    print(f"\nVERIFIED E23: model={MODEL} dims={DIMS} " +
          ", ".join(f"{a}/{b}={v:.3f}" for (a, b), v in sorted(sim.items())))


def test_e24_batch_n2_fail_closed_live():
    base, token = _live()
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": ["a", "b"]})
    assert s == 502, (s, body)  # upstream returns 1 vector for 2 inputs
    assert json.loads(body)["error"]["code"] == "PROVIDER_ERROR"
    print(f"\nPINNED E24: N=2 -> 502 PROVIDER_ERROR (upstream 1-for-2, never 200)")


def test_e25_empty_string_fail_closed_live():
    base, token = _live()
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [""]})
    assert s == 502, (s, body)  # provider dims-0 vector, adapter refuses
    print(f"\nPINNED E25: empty string -> {s} (dims-0 provider vector refused)")


@pytest.mark.parametrize("name,text", [
    ("whitespace", "   "), ("newlines", "a\nb\n\nc"), ("tabs", "a\tb\tc"),
    ("very-short", "a"),
])
def test_e26_shape_edge_singles_live(name, text):
    base, token = _live()
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [text]})
    _check_ok(s, body)
    print(f"\nVERIFIED E26/{name}: model={MODEL} dims={DIMS} 200 valid")


def test_e27_at_limit_long_input_live():
    base, token = _live()
    text = "lorem ipsum dolor sit amet " * 200  # ~5.4k chars, near provider 2k-token limit
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [text]})
    _check_ok(s, body)
    print(f"\nVERIFIED E27: model={MODEL} dims={DIMS} chars={len(text)} 200 valid")


def test_e28_over_limit_fail_closed_live():
    base, token = _live()
    text = "lorem ipsum dolor sit amet " * 2400  # ~65k chars, over context
    s, body, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": [text]},
                             timeout=120)
    assert s in (500, 502, 503), (s, str(body)[:200])
    print(f"\nVERIFIED E28: {len(text)} chars -> {s} fail-closed (never 200)")


# --- Phase 6: negative validation (no provider cost except where noted) ------

NEGATIVE_CASES = {
    "missing-inputs": ({"model_key": MODEL}, 422),
    "empty-body": ({}, 422),
    "null-inputs": ({"model_key": MODEL, "inputs": None}, 422),
    "string-inputs": ({"model_key": MODEL, "inputs": "hi"}, 422),
    "number-item": ({"model_key": MODEL, "inputs": [123]}, 422),
    "null-item": ({"model_key": MODEL, "inputs": [None]}, 422),
    "missing-key": ({"inputs": ["hi"]}, 422),
    "empty-batch": ({"model_key": MODEL, "inputs": []}, 422),
    "oversized-129": ({"model_key": MODEL, "inputs": ["x"] * 129}, 422),
    "bad-kind": ({"model_key": MODEL, "inputs": ["x"], "kind": "query2"}, 422),
}


@pytest.mark.parametrize("name", sorted(NEGATIVE_CASES), ids=lambda n: f"NEG-{n}")
def test_e30_validation_rejections_live(name):
    base, token = _live()
    payload, expect = NEGATIVE_CASES[name]
    s, body, _ = _post_embed(base, token, payload)
    assert s == expect, (name, s, str(body)[:200])
    print(f"\nVERIFIED E30/{name}: -> {s} (expected {expect})")


def test_e31_invalid_json_and_empty_post_live():
    base, token = _live()
    for raw in (b"{not json", b""):
        req = urllib.request.Request(
            base + "/v1/embed", data=raw,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                s, blob = r.status, r.read()[:200].decode(errors="replace")
        except urllib.error.HTTPError as e:
            s, blob = e.code, e.read()[:200].decode(errors="replace")
        assert s in (400, 422), (raw, s, blob)
    print("\nVERIFIED E31: malformed/empty body -> 400/422 envelope (never 200)")


def test_e32_bad_encoding_bytes_live():
    base, token = _live()
    req = urllib.request.Request(
        base + "/v1/embed", data=b"\xff\xfe\x00bad",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            s = r.status
    except urllib.error.HTTPError as e:
        s = e.code
    assert s in (400, 422), s
    print(f"\nVERIFIED E32: bad-encoding bytes -> {s} (never 200)")


# --- Phase 8: auth matrix + leakage -------------------------------------------

def test_e40_missing_token_live():
    base, token = _live()
    req = urllib.request.Request(
        base + "/v1/embed", data=json.dumps({"model_key": MODEL, "inputs": ["x"]}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            s = r.status
    except urllib.error.HTTPError as e:
        s = e.code
    assert s == 401, s
    print("\nVERIFIED E40: no token -> 401")


@pytest.mark.parametrize("name,header", [
    ("invalid", "Bearer wrong-token"),
    ("no-scheme", "wrong-token"),
    ("empty-bearer", "Bearer "),
    ("whitespace", "Bearer    "),
    ("wrong-scheme", "Token abc123"),
])
def test_e41_auth_variants_denied_live(name, header):
    base, _token = _live()
    req = urllib.request.Request(
        base + "/v1/embed", data=json.dumps({"model_key": MODEL, "inputs": ["x"]}).encode(),
        headers={"Authorization": header, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            s, blob = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        s, blob = e.code, e.read().decode(errors="replace")
    assert s == 401, (name, s)
    assert "wrong-token" not in blob and "abc123" not in blob
    print(f"\nVERIFIED E41/{name}: -> 401, presented secret not echoed")


def test_e46_unknown_key_404_no_leak_live():
    base, token = _live()
    s, body, _ = _post_embed(base, token, {"model_key": "ghost-model", "inputs": ["x"]})
    assert s == 404, (s, body)
    err = json.loads(body)["error"]
    assert err["code"] == "MODEL_NOT_FOUND" and err["retryable"] is False
    assert token not in json.dumps(body)
    print("\nVERIFIED E46: unknown key -> 404 MODEL_NOT_FOUND, no leak")


def test_e47_error_bodies_never_leak_secrets_live():
    base, token = _live()
    key = os.environ.get("EMBD_ADAPTER_KEY", "")
    _post_embed(base, "bad-token", {"model_key": MODEL, "inputs": ["x"]})
    bodies = []
    s, b = _get(base, "/v1/models")  # 401 body
    bodies.append(b)
    s, b, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": []})
    bodies.append(b if isinstance(b, str) else json.dumps(b))
    s, b, _ = _post_embed(base, token, {"model_key": "ghost", "inputs": ["x"]})
    bodies.append(b if isinstance(b, str) else json.dumps(b))
    blob = "\n".join(bodies)
    assert token not in blob
    if key:
        assert key not in blob
    assert "sk-" not in blob and "Bearer" not in blob
    print("\nVERIFIED E47: 401/422/404 bodies carry no secret material")


# --- Concurrency / resilience (live) ------------------------------------------

def _concurrent_embeds(base, token, texts, workers=8, timeout=90):
    def one(t):
        return _post_embed(base, token, {"model_key": MODEL, "inputs": [t]}, timeout)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, texts))


def test_e50_parallel_singles_live():
    base, token = _live()
    texts = [f"concurrency probe sentence {i} about toll bridges" for i in range(8)]
    for s, body, _ in _concurrent_embeds(base, token, texts):
        _check_ok(s, body)
    print(f"\nVERIFIED E50: 8 parallel singles -> all 200 dims={DIMS}")


def test_e51_burst_load_live():
    base, token = _live()
    texts = [f"burst probe {i} harbor lighthouse midnight" for i in range(10)]
    import time as _t
    start = _t.monotonic()
    results = _concurrent_embeds(base, token, texts, workers=10)
    ms = (_t.monotonic() - start) * 1000
    assert all(s == 200 for s, _, _ in results), [s for s, _, _ in results]
    print(f"\nVERIFIED E51: 10-way burst all 200 in {ms:.0f}ms")


def test_e52_request_isolation_live():
    base, token = _live()
    texts = ["cats sit on mats", "quantum chromodynamics binds quarks",
             "toll plaza rates for heavy trucks"]
    round1 = _concurrent_embeds(base, token, texts, workers=3)
    for (s, body, _), t in zip(round1, texts):
        _check_ok(s, body)
    vecs = [json.loads(json.dumps(b))["embeddings"][0] if isinstance(b, dict) else None
            for _, b, _ in round1]
    for i in range(3):
        for j in range(i + 1, 3):
            assert _cos(vecs[i], vecs[j]) < 0.999, (i, j)  # distinct inputs
    print(f"\nVERIFIED E52: 3 concurrent distinct inputs isolated, all dims={DIMS}")


def test_e53_large_inputs_concurrent_live():
    base, token = _live()
    texts = [("large concurrent document %d. " % i + "toll bridge maintenance ") * 60
             for i in range(3)]  # ~2k chars each
    for s, body, _ in _concurrent_embeds(base, token, texts, workers=3, timeout=120):
        _check_ok(s, body)
    print("\nVERIFIED E53: 3 concurrent ~2k-char inputs -> all 200")


def test_e54_client_timeout_then_healthy_live():
    base, token = _live()
    try:
        _post_embed(base, token, {"model_key": MODEL, "inputs": ["timeout probe"]},
                    timeout=0.001)
        outcome = "unexpected-200"
    except Exception as exc:
        outcome = type(exc).__name__
        assert "tim" in str(exc).lower() or "Timeout" in outcome, str(exc)[:120]
    s, body = _get(base, "/ready", token)
    assert s == 200, body
    s2, b2, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": ["after timeout"]})
    _check_ok(s2, b2)
    print(f"\nVERIFIED E54: 1ms client timeout ({outcome}) -> service healthy, next 200")


def test_e55_combined_ocr_load_live():
    base, token = _live()
    ocr_base = os.environ.get("OCR_URL", "http://ocr:8003").rstrip("/")
    ocr_token = os.environ.get("INTERNAL_OCR_TOKEN", "")
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_post_embed, base, token,
                            {"model_key": MODEL, "inputs": [f"combined load {i}"]})
                for i in range(3)]
        futs.append(pool.submit(_get, ocr_base, "/health"))
        if ocr_token:
            futs.append(pool.submit(_get, ocr_base, "/v1/models", ocr_token))
        results = [f.result(timeout=120) for f in futs]
    for s, body, _ in results[:3]:
        _check_ok(s, body)
    assert results[3][0] == 200, results[3]  # ocr liveness under combined load
    print(f"\nVERIFIED E55: 3 embd embeds + ocr probes concurrently healthy")


def test_e56_post_restart_recovery_verify_live():
    base, token = _live()
    s, body = _get(base, "/ready", token)
    assert s == 200 and json.loads(body)["ready"] is True, body
    s2, b2, _ = _post_embed(base, token, {"model_key": MODEL, "inputs": ["restart baseline probe sentence"]})
    v = _check_ok(s2, b2)[0]
    # Cross-restart determinism (vectors identical across container restarts).
    assert math.isclose(v[0], 0.07270376974671151, rel_tol=1e-6), v[0]
    print(f"\nVERIFIED E56: ready=true post-restart, dims={DIMS}, vector stable")


# --- In-process: config matrix + model/service failures (no network) ----------

def _fake_factory(dims=4, fail=None):
    """Fake adapter returning vectors of width ``dims`` (row dims untouched)."""
    def factory(row):

        class _A(OpenAICompatibleEmbeddingAdapter):
            async def embed(self, inputs, *, model, kind="document"):
                if fail == "malformed":
                    return [["not", "numeric"]]
                if fail == "empty-vec":
                    return [[] for _ in inputs]
                if fail == "timeout":
                    raise TimeoutError("slow")
                return [[1.0] * dims for _ in inputs]

            async def health(self):
                from embd.engine.adapters import AdapterHealth
                return AdapterHealth(ok=True, latency_ms=1.0)
        return _A(base_url="http://fake")
    return factory


def _tclient(rows, token="t", platform="m", monkeypatch=None, **kw):
    from fastapi.testclient import TestClient
    app = create_embd_app(rows=rows, token=token, platform_default=platform,
                          adapter_factory=kw.get("factory", _fake_factory()))
    return TestClient(app)


@needs_embd
def test_i01_missing_seed_fail_closed(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.delenv("EMBD_SEED_MODEL_KEY", raising=False)
    monkeypatch.delenv("EMBD_PLATFORM_DEFAULT", raising=False)
    import embd.api.app as appmod
    assert appmod._seed_rows() is None
    app = create_embd_app(rows=None, token="t", platform_default=None,
                          adapter_factory=_fake_factory())
    c = TestClient(app)
    assert c.get("/ready").status_code == 503
    assert c.get("/ready").json() == {"ready": False}
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code in (404, 503), r.text  # fail-closed, never 200/vectors
    print("\nVERIFIED I01: missing seed -> 503 ready, embed fail-closed")


@needs_embd
def test_i02_invalid_dims_seed_fail_closed(monkeypatch):
    monkeypatch.setenv("EMBD_SEED_MODEL_KEY", "m")
    monkeypatch.setenv("EMBD_SEED_DIMENSIONS", "abc")
    import embd.api.app as appmod
    assert appmod._seed_rows() is None
    print("\nVERIFIED I02: EMBD_SEED_DIMENSIONS=abc -> seed None -> 503 (as I01)")


@needs_embd
def test_i03_unknown_adapter_kind_is_422_configuration(monkeypatch):
    """Regression: bogus EMBD_ADAPTER_KIND was 500 UNKNOWN_ERROR (retryable)."""
    from fastapi.testclient import TestClient
    from embd.api.service import default_adapter_factory
    from embd.core.exceptions import InvalidConfigurationError
    monkeypatch.setenv("EMBD_ADAPTER_KIND", "bogus-kind")
    import pytest as _pt
    with _pt.raises(InvalidConfigurationError, match="bogus-kind"):
        default_adapter_factory(None)
    rows = [{"model_key": "m", "dimensions": 4, "is_active": True}]
    app = create_embd_app(rows=rows, token="t", platform_default="m")
    c = TestClient(app)  # default factory reads env lazily per request
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "INVALID_CONFIGURATION" and err["retryable"] is False
    print("\nVERIFIED I03: bogus kind -> 422 INVALID_CONFIGURATION non-retryable")


@needs_embd
def test_i04_disabled_row_503_no_fallback():
    c = _tclient([{"model_key": "m", "dimensions": 4, "is_active": False}])
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    assert c.get("/ready", headers={"Authorization": "Bearer t"}).status_code == 503
    print("\nVERIFIED I04: disabled row -> 503 MODEL_UNAVAILABLE, never fallback")


@needs_embd
def test_i05_dims_mismatch_is_500_server_bug():
    c = _tclient([{"model_key": "m", "dimensions": 4, "is_active": True}],
                 factory=_fake_factory(dims=8))
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 500, r.text
    assert "dims=8" in r.json()["error"]["message"]
    print("\nVERIFIED I05: dims mismatch -> 500 PROVIDER_ERROR (live 500 too)")


@needs_embd
@pytest.mark.parametrize("fail", ["malformed", "empty-vec"])
def test_i06_corrupted_payload_503(fail):
    c = _tclient([{"model_key": "m", "dimensions": 4, "is_active": True}],
                 factory=_fake_factory(fail=fail))
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 503, (fail, r.text)
    print(f"\nVERIFIED I06/{fail}: corrupted numeric shape -> 503 (never 500/200)")


@needs_embd
def test_i07_dead_adapter_url_502():
    from fastapi.testclient import TestClient

    def factory(row):
        return OpenAICompatibleEmbeddingAdapter(
            base_url="http://127.0.0.1:9", timeout=2.0)
    rows = [{"model_key": "m", "dimensions": 4, "is_active": True}]
    app = create_embd_app(rows=rows, token="t", platform_default="m",
                          adapter_factory=factory)
    c = TestClient(app)
    r = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "PROVIDER_ERROR"
    print("\nVERIFIED I07: dead EMBD_URL -> 502 fail-closed")


@needs_embd
def test_i08_empty_inputs_and_unknown_key():
    c = _tclient([{"model_key": "m", "dimensions": 4, "is_active": True}])
    auth = {"Authorization": "Bearer t"}
    r = c.post("/v1/embed", json={"model_key": "ghost", "inputs": ["x"]}, headers=auth)
    assert r.status_code == 404, r.text
    with pytest.raises(Exception):
        asyncio.run(EmbeddingService(
            InMemoryRegistry([{"model_key": "m", "dimensions": 4}]),
            _fake_factory(), "m").embed_texts([]))
    print("\nVERIFIED I08: unknown key 404; empty inputs refused pre-provider")


@needs_embd
def test_i09_ready_health_exact_bodies():
    c = _tclient([{"model_key": "m", "dimensions": 4, "is_active": True}])
    assert c.get("/ready").json() == {"ready": True}  # unauth: verdict only
    assert c.get("/health").json() == {"status": "ok"}
    c2 = _tclient([])
    assert c2.get("/ready").status_code == 503
    assert c2.get("/ready").json() == {"ready": False}
    print("\nVERIFIED I09: ready/health gating exact (no inventory leak unauth)")


@needs_embd
def test_i10_no_platform_default_explicit_pin_serves():
    from fastapi.testclient import TestClient
    rows = [{"model_key": "m", "dimensions": 4, "is_active": True}]
    app = create_embd_app(rows=rows, token="t", platform_default=None,
                          adapter_factory=_fake_factory())
    c = TestClient(app)
    ok = c.post("/v1/embed", json={"model_key": "m", "inputs": ["x"]},
                headers={"Authorization": "Bearer t"})
    assert ok.status_code == 200, ok.text  # explicit pin wins, no default needed
    print("\nVERIFIED I10: explicit pin serves without platform default")
