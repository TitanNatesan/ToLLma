"""Exhaustive embd verification (model-agnostic contract era).

Live model: BAAI/bge-small-en-v1.5, 384 dims (raw HF deployment id on the
wire), served by the shared embd service. Server L2-normalizes; repeat
calls are exactly deterministic. Pooling type is NOT observable from
vectors (documented N/A).

Wire contract (new): POST /v1/embeddings {"model","input","kind"} ->
{"model","revision","dimensions","embeddings","usage","request_id",
"took_ms"}. Legacy POST /v1/embed {"model_key","inputs"} is KEPT on the
same engine (Deprecation header); only the platform-default alias and the
ACTIVE deployment id serve — the dropped qwen alias 404s with a hint
naming the serving model + dims. Readiness is open-verdict
{"ready","lifecycle","last_validate_ts"} (no inventory leak unauth);
GET /v1/status reports the SERVING model (never the configured id);
GET /v1/models carries live dims + static dims hints; admin benchmark
takes {"texts"} end-to-end.

Run live (inside compose network, token from env only, never printed):
  docker exec tollms-backend python -m pytest tests/test_embd_exhaustive.py -q
Run unit/in-process (host, no network/DB):
  backend/.venv/bin/pytest tests/test_embd_exhaustive.py -q -k "not live"

Live tests SKIP (BLOCKED) without INTERNAL_EMBED_TOKEN or reachability.
Qwen-2048d SERVING batteries SKIP unless Qwen/Qwen3-VL-Embedding-2B is the
active model (weights cached but this box cannot hold Qwen under the 2g
cap — documented, never run). bge-serving equivalents are LIVE, not
skipped. In-process tests always run. No PG, no Valkey touched.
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
    from embd.core.exceptions import InvalidConfigurationError  # noqa: E402
    from embd.engine.catalog import get_spec as _get_spec  # noqa: E402
    from embd.engine.config import EmbdConfig  # noqa: E402
    from embd.engine.manager import ModelManager  # noqa: E402
    HAS_EMBD = True
except Exception:
    HAS_EMBD = False

BGE_MODEL = "BAAI/bge-small-en-v1.5"
BGE_DIMS = 384
BGE_REV = _get_spec(BGE_MODEL).revision if HAS_EMBD else ""
QWEN_DEPLOY = "Qwen/Qwen3-VL-Embedding-2B"
QWEN_ALIAS = "qwen3-vl-embedding-2b"  # dropped legacy alias: 404 + hint
QWEN_DIMS = 2048
MINILM_DEPLOY = ("sentence-transformers/"
                 "paraphrase-multilingual-MiniLM-L12-v2")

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


def _qwen():
    """Qwen-serving gate: SKIP unless Qwen is the ACTIVE model.

    Weights are cached but this box cannot hold Qwen under the 2g cap, so
    the Qwen batteries document the contract without running it.
    """
    base, token = _live()
    s, body, _ = _post_embeddings(base, token, QWEN_DEPLOY, ["probe"])
    if s != 200:
        pytest.skip(
            "needs Qwen/Qwen3-VL-Embedding-2B serving: weights cached but "
            "box can't hold it under the 2g cap (active serves bge-small)")
    return base, token


def _get(base, path, token=None, timeout=15):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def _post(base, path, token, payload, timeout=120):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    req = urllib.request.Request(
        base + path, data=data,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            try:
                return r.status, json.loads(raw), dict(r.headers)
            except ValueError:
                return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), {}


def _post_embeddings(base, token, model, texts, kind="document", timeout=120):
    body: dict = {"input": texts, "kind": kind}
    if model is not None:
        body["model"] = model
    return _post(base, "/v1/embeddings", token, body, timeout)


def _post_legacy(base, token, model_key, inputs, timeout=120):
    return _post(base, "/v1/embed", token,
                 {"model_key": model_key, "inputs": inputs}, timeout)


def _check_ok(status, body, expect_n=1, model=BGE_MODEL, dims=BGE_DIMS):
    assert status == 200, body
    assert set(body) >= {"model", "revision", "dimensions", "embeddings"}, body
    assert body["model"] == model, body["model"]
    assert body["dimensions"] == dims, body["dimensions"]
    assert isinstance(body["embeddings"], list) and len(body["embeddings"]) == expect_n
    for v in body["embeddings"]:
        assert len(v) == dims, len(v)
        assert all(math.isfinite(x) for x in v)
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-3)
    return body["embeddings"]


def _check_ok_qwen(status, body, expect_n=1):
    return _check_ok(status, body, expect_n=expect_n,
                     model=QWEN_DEPLOY, dims=QWEN_DIMS)


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b))  # L2-normalized: dot == cosine


# --- Phase 1: config audit (live surface) ------------------------------------

def test_e01_catalog_contract_live():
    base, token = _live()
    s, body = _get(base, "/v1/models", token)
    assert s == 200, body
    rows = json.loads(body)
    by_id = {r["model_id"]: r for r in rows}
    assert BGE_MODEL in by_id, sorted(by_id)
    row = by_id[BGE_MODEL]
    # Live revision: equals the serving status revision (in-container the embd
    # package is not importable so BGE_REV is "": never assert "" against live).
    s_st, st_body = _get(base, "/v1/status", token)
    assert s_st == 200, st_body
    live_rev = json.loads(st_body)["revision"]
    assert row["revision"] == live_rev and live_rev, row
    if BGE_REV:
        assert row["revision"] == BGE_REV, row
    assert row["dimensions"] == BGE_DIMS and row["dims"] == BGE_DIMS
    assert row["dimensions_hint"] == BGE_DIMS  # static planning hint
    assert row["downloaded"] is True and row["active"] is True
    assert row["metric"] == "cosine" and row["gated"] is False
    assert row["modalities"] == ["text"] and "text_embedding" in row["capabilities"]
    rest = [r for r in rows if r["model_id"] != BGE_MODEL]
    assert rest, "catalog must list the full verified set"
    assert all(r["active"] is False and r["dimensions"] is None for r in rest)
    print(f"\nVERIFIED E01: catalog active={BGE_MODEL} dims={BGE_DIMS} "
          f"entries={len(rows)}")


def test_e02_health_ready_gating_and_surface_live():
    base, token = _live()
    assert json.loads(_get(base, "/health")[1]) == {"status": "ok"}
    assert json.loads(_get(base, "/v1/health")[1]) == {"status": "ok"}
    s, open_body = _get(base, "/ready")
    assert s == 200, open_body
    verdict = json.loads(open_body)
    # Open verdict only: no inventory leak (neither model_keys nor model_id).
    assert set(verdict) == {"ready", "lifecycle", "last_validate_ts"}, verdict
    assert verdict["ready"] is True and verdict["lifecycle"] == "READY"
    assert isinstance(verdict["last_validate_ts"], float)
    s, authed = _get(base, "/ready", token)
    assert s == 200, authed
    full = json.loads(authed)
    assert full["model_id"] == BGE_MODEL and full["dimensions"] == BGE_DIMS
    assert full["detail"] == "" and full["ready"] is True
    s, health = _get(base, "/health", token)
    assert s == 200 and json.loads(health)["model_keys"] == [BGE_MODEL]
    s, mb = _get(base, "/v1/max-batch")
    assert s == 200 and json.loads(mb) == {"max_batch": 128}
    # Status reports the SERVING model (never a configured id).
    s, st = _get(base, "/v1/status", token)
    assert s == 200, st
    status = json.loads(st)
    assert status["model_id"] == BGE_MODEL and status["dimensions"] == BGE_DIMS
    assert status["lifecycle"] == "READY"
    print("\nVERIFIED E02: open verdict gated inventory, status=serving, "
          "max_batch=128")


def test_e03_no_host_port_external_denial():
    try:
        socket.create_connection(("127.0.0.1", 8002), timeout=3).close()
        raise AssertionError("embd reachable on host loopback: externally exposed")
    except (ConnectionRefusedError, socket.timeout, OSError):
        print("\nVERIFIED E03: 127.0.0.1:8002 refused (internal-only, no host port)")


# --- Phase 3: positive battery on bge (LIVE, one call each) ------------------

VARIETIES = {
    "short": "hello world",
    "multi": "The toll bridge spans the river. Traffic flows north at dawn.",
    "paragraph": ("Toll roads fund maintenance through user fees. Proponents argue "
                  "that direct pricing aligns costs with use, while critics note "
                  "equity concerns for commuters with few alternatives.anna"),
    "long": ("lorem ipsum dolor sit amet consectetur adipiscing elit " * 40),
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
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, [VARIETIES[name]])
    vecs = _check_ok(s, body)
    print(f"\nVERIFIED E10/{name}: model={BGE_MODEL} dims={BGE_DIMS} "
          f"chars={len(VARIETIES[name])} norm={math.sqrt(sum(x*x for x in vecs[0])):.4f}")


def test_e10b_model_omitted_serves_active_live():
    base, token = _live()
    s, body, _ = _post_embeddings(base, token, None, ["hello"])
    vecs = _check_ok(s, body)
    assert body["model"] == BGE_MODEL
    print(f"\nVERIFIED E10b: omitted model -> active {BGE_MODEL} "
          f"norm={math.sqrt(sum(x*x for x in vecs[0])):.4f}")


def test_e22_determinism_repeat_and_cross_request_live():
    base, token = _live()
    s1, b1, _ = _post_embeddings(base, token, BGE_MODEL, [VARIETIES["short"]])
    s2, b2, _ = _post_embeddings(base, token, BGE_MODEL, [VARIETIES["short"]])
    v1 = _check_ok(s1, b1)[0]
    v2 = _check_ok(s2, b2)[0]
    assert v1 == v2  # exact repeat determinism (normalized server-side)
    print(f"\nVERIFIED E22: model={BGE_MODEL} dims={BGE_DIMS} repeat identical, "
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
        s, body, _ = _post_embeddings(base, token, BGE_MODEL, [t])
        vec[k] = _check_ok(s, body)[0]
    sim = {pair: _cos(vec[a], vec[b]) for pair in
           [("s1", "s2"), ("s1", "s3"), ("s4", "s5"), ("s4", "s3"), ("s1", "s4")]
           for a, b in [pair]}
    assert sim[("s1", "s2")] > sim[("s1", "s3")], sim
    assert sim[("s4", "s5")] > sim[("s4", "s3")], sim
    print(f"\nVERIFIED E23: model={BGE_MODEL} dims={BGE_DIMS} " +
          ", ".join(f"{a}/{b}={v:.3f}" for (a, b), v in sorted(sim.items())))


def test_e24_batch_n2_returns_two_vectors_live():
    base, token = _live()
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, ["a", "b"])
    assert s == 200, (s, body)
    vecs = _check_ok(s, body, expect_n=2)
    assert vecs[0] != vecs[1]  # distinct inputs, distinct vectors
    print(f"\nVERIFIED E24: N=2 -> 200 with 2x{BGE_DIMS}d vectors")


def test_e25_empty_string_embeds_live():
    base, token = _live()
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, [""])
    assert s == 200, (s, body)
    _check_ok(s, body)
    print(f"\nVERIFIED E25: empty string -> 200 valid {BGE_DIMS}d vector")


@pytest.mark.parametrize("name,text", [
    ("whitespace", "   "), ("newlines", "a\nb\n\nc"), ("tabs", "a\tb\tc"),
    ("very-short", "a"),
])
def test_e26_shape_edge_singles_live(name, text):
    base, token = _live()
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, [text])
    _check_ok(s, body)
    print(f"\nVERIFIED E26/{name}: model={BGE_MODEL} dims={BGE_DIMS} 200 valid")


def test_e27_at_limit_long_input_live():
    base, token = _live()
    text = "lorem ipsum dolor sit amet " * 80  # ~2.2k chars
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, [text], timeout=300)
    _check_ok(s, body)
    print(f"\nVERIFIED E27: model={BGE_MODEL} dims={BGE_DIMS} chars={len(text)} 200 valid")


def test_e28_over_limit_fail_closed_live():
    # The service caps inputs at 15000 chars (embd/api/schemas.py
    # MAX_INPUT_CHARS) -- a 65k-char input 422s without burning inference.
    base, token = _live()
    text = "lorem ipsum dolor sit amet " * 2400  # ~65k chars, over the cap
    s, body, _ = _post_embeddings(base, token, BGE_MODEL, [text])
    assert s == 422, (s, str(body)[:200])
    assert "15000" in str(body), str(body)[:200]
    print(f"\nVERIFIED E28: {len(text)} chars -> 422 (15000-char cap, no inference)")


# --- Phase 3b: Qwen-2048d SERVING batteries (gated, SKIP unless serving) ------

def test_q10_qwen_variety_serving_live():
    base, token = _qwen()
    for name in ("short", "multi", "unicode"):
        s, body, _ = _post_embeddings(base, token, QWEN_DEPLOY, [VARIETIES[name]])
        _check_ok_qwen(s, body)
    print(f"\nVERIFIED Q10: {QWEN_DEPLOY} {QWEN_DIMS}d variety (serving)")


def test_q22_qwen_determinism_serving_live():
    base, token = _qwen()
    s1, b1, _ = _post_embeddings(base, token, QWEN_DEPLOY, [VARIETIES["short"]])
    s2, b2, _ = _post_embeddings(base, token, QWEN_DEPLOY, [VARIETIES["short"]])
    assert _check_ok_qwen(s1, b1)[0] == _check_ok_qwen(s2, b2)[0]
    print(f"\nVERIFIED Q22: {QWEN_DEPLOY} repeat identical (serving)")


def test_q23_qwen_semantic_serving_live():
    base, token = _qwen()
    vec = {}
    for k in ("s1", "s2", "s3"):
        s, body, _ = _post_embeddings(base, token, QWEN_DEPLOY, [SEMANTIC[k]])
        vec[k] = _check_ok_qwen(s, body)[0]
    assert _cos(vec["s1"], vec["s2"]) > _cos(vec["s1"], vec["s3"]), vec
    print(f"\nVERIFIED Q23: {QWEN_DEPLOY} semantic ordering (serving)")


# --- Phase 6: negative validation (no provider cost) --------------------------

NEGATIVE_CASES = {
    "missing-input": ({"model": BGE_MODEL}, 422),
    "empty-body": ({}, 422),
    "null-input": ({"model": BGE_MODEL, "input": None}, 422),
    "string-input": ({"model": BGE_MODEL, "input": "hi"}, 422),
    "number-item": ({"model": BGE_MODEL, "input": [123]}, 422),
    "null-item": ({"model": BGE_MODEL, "input": [None]}, 422),
    "empty-batch": ({"model": BGE_MODEL, "input": []}, 422),
    "oversized-129": ({"model": BGE_MODEL, "input": ["x"] * 129}, 422),
    "bad-kind": ({"model": BGE_MODEL, "input": ["x"], "kind": "query2"}, 422),
    "unknown-model": ({"model": "ghost-model", "input": ["x"]}, 404),
}


@pytest.mark.parametrize("name", sorted(NEGATIVE_CASES), ids=lambda n: f"NEG-{n}")
def test_e30_validation_rejections_live(name):
    base, token = _live()
    payload, expect = NEGATIVE_CASES[name]
    s, body, _ = _post(base, "/v1/embeddings", token, payload)
    assert s == expect, (name, s, str(body)[:200])
    print(f"\nVERIFIED E30/{name}: -> {s} (expected {expect})")


def test_e31_invalid_json_and_empty_post_live():
    base, token = _live()
    for raw in (b"{not json", b""):
        s, body, _ = _post(base, "/v1/embeddings", token, raw, timeout=15)
        assert s in (400, 422), (raw, s, str(body)[:200])
    print("\nVERIFIED E31: malformed/empty body -> 400/422 envelope (never 200)")


def test_e32_bad_encoding_bytes_live():
    base, token = _live()
    s, body, _ = _post(base, "/v1/embeddings", token, b"\xff\xfe\x00bad",
                       timeout=15)
    assert s in (400, 422), (s, str(body)[:200])
    print(f"\nVERIFIED E32: bad-encoding bytes -> {s} (never 200)")


def _tiny_png_b64() -> str:
    import base64
    import io as _io
    from PIL import Image
    buf = _io.BytesIO()
    Image.new("RGB", (32, 32), (200, 30, 30)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_e33_embed_image_validation_live():
    base, token = _live()
    tiny = _tiny_png_b64()
    s, body, _ = _post(base, "/v1/embed-image", token,
                       {"model_key": BGE_MODEL, "images_b64": ["!!!not-base64!!!"]})
    assert s == 422, (s, body)
    s, body, _ = _post(base, "/v1/embed-image", token,
                       {"model_key": BGE_MODEL, "images_b64": [tiny] * 33})
    assert s == 422, (s, body)  # max 32 images per request
    big = tiny * 200000  # >10MB decoded: over the per-image byte cap
    s, body, _ = _post(base, "/v1/embed-image", token,
                       {"model_key": BGE_MODEL, "images_b64": [big]})
    assert s == 422, (s, str(body)[:200])
    assert "wrong-token" not in str(body)
    # Text-only active model: even a valid image is 422 (capability, never
    # silent text fallback). The multimodal roundtrip needs Qwen serving.
    s, body, _ = _post(base, "/v1/embed-image", token,
                       {"model_key": BGE_MODEL, "images_b64": [tiny]})
    assert s == 422, (s, str(body)[:200])
    print("\nVERIFIED E33: embed-image corrupt/oversized-batch/oversized-bytes/"
          "text-only-capability -> 422")


def test_e33b_embed_image_roundtrip_qwen_serving_live():
    base, token = _qwen()
    tiny = _tiny_png_b64()
    s, body, _ = _post(base, "/v1/embed-image", token,
                       {"model_key": QWEN_DEPLOY, "images_b64": [tiny]},
                       timeout=300)
    vecs = _check_ok_qwen(s, body)
    assert math.isclose(math.sqrt(sum(x * x for x in vecs[0])), 1.0, rel_tol=1e-3)
    print(f"\nVERIFIED E33b: qwen embed-image 200 dims={QWEN_DIMS} (serving)")


def test_e34_legacy_embed_contract_live():
    base, token = _live()
    # Active deployment id serves on the legacy path (same engine).
    s, body, headers = _post_legacy(base, token, BGE_MODEL, ["hello"])
    assert s == 200, (s, body)
    assert set(body) >= {"model_key", "dimensions", "embeddings"}, body
    assert body["model_key"] == BGE_MODEL and body["dimensions"] == BGE_DIMS
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered.get("deprecation") == "true", headers
    # The platform-default alias resolves to the ACTIVE model.
    s, body, _ = _post_legacy(base, token, "platform-default", ["hello"])
    assert s == 200, (s, body)
    assert body["model_key"] == BGE_MODEL and body["dimensions"] == BGE_DIMS
    # The dropped qwen alias 404s with a hint naming serving model + dims.
    s, body, _ = _post_legacy(base, token, QWEN_ALIAS, ["hello"])
    assert s == 404, (s, body)
    err = json.loads(body)["error"] if isinstance(body, str) else body["error"]
    assert err["code"] == "MODEL_NOT_FOUND" and err["retryable"] is False
    blob = json.dumps(body) if not isinstance(body, str) else body
    assert BGE_MODEL in blob and str(BGE_DIMS) in blob, blob[:200]
    # Unknown keys 404 the same way.
    s, body, _ = _post_legacy(base, token, "ghost-model", ["hello"])
    assert s == 404, (s, body)
    print("\nVERIFIED E34: legacy /v1/embed active+alias 200 (deprecated), "
          "qwen-alias/ghost 404 with serving hint")


def test_e35_embed_image_auth_required_live():
    base, token = _live()
    tiny = _tiny_png_b64()
    payload = json.dumps(
        {"model_key": BGE_MODEL, "images_b64": [tiny]}).encode()
    for name, headers in (
            ("missing", {"Content-Type": "application/json"}),
            ("wrong", {"Authorization": "Bearer wrong-token",
                       "Content-Type": "application/json"})):
        req = urllib.request.Request(base + "/v1/embed-image", data=payload,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                s, blob = r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            s, blob = e.code, e.read().decode(errors="replace")
        assert s == 401, (name, s)
        assert "wrong-token" not in blob
    assert token  # silence linters: live token stays in env, never in bodies
    print("\nVERIFIED E35: embed-image missing/wrong token -> 401, no leak")


# --- Phase 8: auth matrix + leakage -------------------------------------------

def test_e40_missing_token_live():
    base, _token = _live()
    s, body, _ = _post(base, "/v1/embeddings", "no-token-ignored",
                       {"model": BGE_MODEL, "input": ["x"]})
    # NOTE: _post always sends a Bearer; craft the truly-missing case raw.
    req = urllib.request.Request(
        base + "/v1/embeddings",
        data=json.dumps({"model": BGE_MODEL, "input": ["x"]}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            s = r.status
    except urllib.error.HTTPError as e:
        s = e.code
    assert s == 401, s
    assert _token  # live token stays in env, never asserted on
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
        base + "/v1/embeddings",
        data=json.dumps({"model": BGE_MODEL, "input": ["x"]}).encode(),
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
    s, body, _ = _post_embeddings(base, token, "ghost-model", ["x"])
    assert s == 404, (s, body)
    err = body["error"] if isinstance(body, dict) else json.loads(body)["error"]
    assert err["code"] == "MODEL_NOT_FOUND" and err["retryable"] is False
    assert token not in json.dumps(body)
    print("\nVERIFIED E46: unknown key -> 404 MODEL_NOT_FOUND, no leak")


def test_e47_error_bodies_never_leak_secrets_live():
    base, token = _live()
    _post_embeddings(base, "bad-token", BGE_MODEL, ["x"])  # 401, ignored
    bodies = []
    s, b = _get(base, "/v1/models")  # 401 body
    bodies.append(b)
    s, b, _ = _post_embeddings(base, token, BGE_MODEL, [])
    bodies.append(b if isinstance(b, str) else json.dumps(b))
    s, b, _ = _post_embeddings(base, token, "ghost", ["x"])
    bodies.append(b if isinstance(b, str) else json.dumps(b))
    blob = "\n".join(bodies)
    assert token not in blob
    assert "sk-" not in blob and "Bearer" not in blob
    print("\nVERIFIED E47: 401/422/404 bodies carry no secret material")


# --- Concurrency / resilience (live, bge is fast) ------------------------------

def _concurrent_embeds(base, token, texts, workers=8, timeout=120):
    def one(t):
        return _post_embeddings(base, token, BGE_MODEL, [t], timeout=timeout)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, texts))


def test_e50_parallel_singles_live():
    base, token = _live()
    texts = [f"concurrency probe sentence {i} about toll bridges" for i in range(8)]
    for s, body, _ in _concurrent_embeds(base, token, texts):
        _check_ok(s, body)
    print(f"\nVERIFIED E50: 8 parallel singles -> all 200 dims={BGE_DIMS}")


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
    vecs = [b["embeddings"][0] if isinstance(b, dict) else None
            for _, b, _ in round1]
    for i in range(3):
        for j in range(i + 1, 3):
            assert _cos(vecs[i], vecs[j]) < 0.999, (i, j)  # distinct inputs
    print(f"\nVERIFIED E52: 3 concurrent distinct inputs isolated, all dims={BGE_DIMS}")


def test_e53_large_inputs_concurrent_live():
    base, token = _live()
    texts = [("large concurrent document %d. " % i + "toll bridge maintenance ") * 25
              for i in range(3)]
    for s, body, _ in _concurrent_embeds(base, token, texts, workers=3, timeout=300):
        _check_ok(s, body)
    print("\nVERIFIED E53: 3 concurrent ~850-char inputs -> all 200")


def test_e54_client_timeout_then_healthy_live():
    base, token = _live()
    try:
        _post_embeddings(base, token, BGE_MODEL, ["timeout probe"], timeout=0.001)
        outcome = "unexpected-200"
    except Exception as exc:
        outcome = type(exc).__name__
        assert "tim" in str(exc).lower() or "Timeout" in outcome, str(exc)[:120]
    s, body = _get(base, "/ready", token)
    assert s == 200, body
    s2, b2, _ = _post_embeddings(base, token, BGE_MODEL, ["after timeout"])
    _check_ok(s2, b2)
    print(f"\nVERIFIED E54: 1ms client timeout ({outcome}) -> service healthy, next 200")


def test_e55_combined_ocr_load_live():
    base, token = _live()
    ocr_base = os.environ.get("OCR_URL", "http://ocr:8003").rstrip("/")
    try:
        with urllib.request.urlopen(ocr_base + "/health", timeout=10) as r:
            assert r.status == 200
    except Exception:
        pytest.skip("BLOCKED: ocr unreachable (embd unaffected)")
    ocr_token = os.environ.get("INTERNAL_OCR_TOKEN", "")
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_post_embeddings, base, token, BGE_MODEL,
                            [f"combined load {i}"])
                for i in range(3)]
        futs.append(pool.submit(_get, ocr_base, "/health"))
        if ocr_token:
            futs.append(pool.submit(_get, ocr_base + "/v1/models", ocr_token))
        results = [f.result(timeout=180) for f in futs]
    for s, body, _ in results[:3]:
        _check_ok(s, body)
    assert results[3][0] == 200, results[3]  # ocr liveness under combined load
    print("\nVERIFIED E55: 3 embd embeds + ocr probes concurrently healthy")


def test_e56_readiness_stable_repeat_verify_live():
    base, token = _live()
    s, body = _get(base, "/ready", token)
    assert s == 200 and json.loads(body)["ready"] is True, body
    payload = [VARIETIES["short"]]
    s1, b1, _ = _post_embeddings(base, token, BGE_MODEL, payload)
    s2, b2, _ = _post_embeddings(base, token, BGE_MODEL, payload)
    v1 = _check_ok(s1, b1)[0]
    v2 = _check_ok(s2, b2)[0]
    # Local engine is exactly deterministic (same input -> identical vector,
    # including across container restarts against the same cached weights).
    assert v1 == v2
    print(f"\nVERIFIED E56: ready=true stable, dims={BGE_DIMS}, "
          f"repeat identical v0={v1[0]:.6f}")


# --- In-process: config lifecycle + serving guards (no network) ----------------

class _FakeRuntime:
    """Deterministic 2-d normalized vectors; counts calls (probe detection)."""

    context_length = 512

    def __init__(self):
        self.calls: list = []

    def load(self):
        pass

    async def embed(self, texts, kind="document"):
        self.calls.append((tuple(texts), kind))
        return [[0.6, 0.8] for _ in texts]


def _cfg(tmp_path, **kw):
    base = dict(model_id=BGE_MODEL, revision=BGE_REV, cache_dir=str(tmp_path),
                auto_download=False, auto_load=False)
    base.update(kw)
    return EmbdConfig(**base)


def _ready_manager(monkeypatch, tmp_path, runtime=None):
    """READY manager: stubbed download + runtime build (no weights)."""
    from embd.engine import downloader
    runtime = runtime or _FakeRuntime()
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": BGE_REV, "bytes": 1})
    monkeypatch.setattr(downloader, "snapshot_path_for",
                        lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(downloader, "is_downloaded", lambda *a, **k: True)
    monkeypatch.setattr(downloader, "cache_bytes", lambda *a, **k: 123456)
    monkeypatch.setattr(ModelManager, "_build_runtime",
                        lambda self, mid, rev, snap: ("st-text", runtime))
    manager = ModelManager(_cfg(tmp_path))
    assert asyncio.run(manager._load_active(BGE_MODEL, BGE_REV)) is True
    assert manager.ready and manager.lifecycle == "READY"
    assert manager.active.dimensions == 2  # live-detected, never hardcoded
    return manager, runtime


def _app(manager, token="t"):
    return create_embd_app(config=manager._config, token=token, manager=manager)


def _auth(token="t"):
    return {"Authorization": f"Bearer {token}"}


@needs_embd
def test_i01_unconfigured_fail_closed(tmp_path):
    """No load yet -> 503 /ready + embed fail-closed (never 200/vectors)."""
    from fastapi.testclient import TestClient
    manager = ModelManager(_cfg(tmp_path))
    c = TestClient(_app(manager))
    r = c.get("/ready")
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["ready"] is False and body["lifecycle"] == "CONFIGURED"
    assert body["last_validate_ts"] is None
    assert "model_id" not in body and "model_keys" not in body  # no leak
    r = c.post("/v1/embeddings", json={"input": ["x"]}, headers=_auth())
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    print("\nVERIFIED I01: unconfigured -> 503 ready, embed fail-closed")


@needs_embd
def test_i02_unknown_model_id_config_fail_closed(monkeypatch):
    """Invalid EMBD_MODEL_ID is a boot error (never a silent fallback)."""
    monkeypatch.setenv("EMBD_MODEL_ID", "openai/text-embedding-3-small")
    with pytest.raises(InvalidConfigurationError):
        from embd.engine.config import load_config
        load_config()
    print("\nVERIFIED I02: EMBD_MODEL_ID=unknown -> InvalidConfigurationError")


@needs_embd
def test_i03_bad_kind_is_422_configuration(monkeypatch, tmp_path):
    """Regression: bogus kind is 422 VALIDATION_ERROR, non-retryable (never 500)."""
    from fastapi.testclient import TestClient
    manager, _ = _ready_manager(monkeypatch, tmp_path)
    c = TestClient(_app(manager))
    r = c.post("/v1/embeddings",
               json={"model": BGE_MODEL, "input": ["x"], "kind": "query2"},
               headers=_auth())
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["retryable"] is False
    print("\nVERIFIED I03: bogus kind -> 422 VALIDATION_ERROR non-retryable")


@needs_embd
def test_i04_not_ready_503_no_fallback(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from embd.engine import downloader
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("weights missing")))
    manager = ModelManager(_cfg(tmp_path, auto_download=True, auto_load=True))
    asyncio.run(manager.startup())
    assert manager.lifecycle == "FAILED" and not manager.ready
    c = TestClient(_app(manager))
    r = c.post("/v1/embeddings", json={"input": ["x"]}, headers=_auth())
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    assert c.get("/ready", headers=_auth()).status_code == 503
    print("\nVERIFIED I04: failed load -> 503 MODEL_UNAVAILABLE, never fallback")


@needs_embd
def test_i05_corrupt_test_inference_never_serves(monkeypatch, tmp_path):
    """Load-time validation: invalid probe vectors -> FAILED, dims never served."""
    from fastapi.testclient import TestClient

    class _Bad(_FakeRuntime):
        async def embed(self, texts, kind="document"):
            return [[] for _ in texts]

    from embd.engine import downloader
    monkeypatch.setattr(downloader, "ensure_model_cached",
                        lambda *a, **k: {"snapshot": str(tmp_path),
                                         "revision": BGE_REV, "bytes": 1})
    monkeypatch.setattr(downloader, "snapshot_path_for",
                        lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(ModelManager, "_build_runtime",
                        lambda self, mid, rev, snap: ("st-text", _Bad()))
    manager = ModelManager(_cfg(tmp_path))
    assert asyncio.run(manager._load_active(BGE_MODEL, BGE_REV)) is False
    assert manager.lifecycle == "FAILED" and manager.active is None
    c = TestClient(_app(manager))
    assert c.get("/ready").status_code == 503
    r = c.post("/v1/embeddings", json={"input": ["x"]}, headers=_auth())
    assert r.status_code == 503, r.text  # never 500/200 on corrupt shape
    print("\nVERIFIED I05: corrupt probe vectors -> FAILED, never served")


@needs_embd
def test_i06_serve_time_failure_fail_closed(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from embd.engine.types import EmbeddingModelUnavailableError
    runtime = _FakeRuntime()

    async def _boom(texts, kind="document"):
        raise EmbeddingModelUnavailableError("fake backend down")

    manager, _ = _ready_manager(monkeypatch, tmp_path, runtime=runtime)
    runtime.embed = _boom
    c = TestClient(_app(manager))
    r = c.post("/v1/embeddings", json={"input": ["x"]}, headers=_auth())
    assert r.status_code == 503, r.text
    print("\nVERIFIED I06: serve-time backend failure -> 503 (never 200/500)")


@needs_embd
def test_i07_dead_runtime_502(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    runtime = _FakeRuntime()

    async def _conn(texts, kind="document"):
        raise ConnectionError("refused")

    manager, _ = _ready_manager(monkeypatch, tmp_path, runtime=runtime)
    runtime.embed = _conn
    c = TestClient(_app(manager))
    r = c.post("/v1/embeddings", json={"input": ["x"]}, headers=_auth())
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "PROVIDER_ERROR"
    print("\nVERIFIED I07: dead runtime transport -> 502 fail-closed")


@needs_embd
def test_i08_empty_inputs_and_unknown_key(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    manager, runtime = _ready_manager(monkeypatch, tmp_path)
    c = TestClient(_app(manager))
    before = len(runtime.calls)
    r = c.post("/v1/embeddings", json={"model": "ghost", "input": ["x"]},
               headers=_auth())
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "MODEL_NOT_FOUND"
    r = c.post("/v1/embeddings", json={"input": []}, headers=_auth())
    assert r.status_code == 422, r.text
    assert len(runtime.calls) == before  # rejected before any inference
    print("\nVERIFIED I08: unknown key 404; empty inputs 422 pre-inference")


@needs_embd
def test_i09_ready_health_exact_bodies(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    manager, _ = _ready_manager(monkeypatch, tmp_path)
    c = TestClient(_app(manager))
    open_body = c.get("/ready").json()  # unauth: verdict only
    assert set(open_body) == {"ready", "lifecycle", "last_validate_ts"}
    assert open_body["ready"] is True and open_body["lifecycle"] == "READY"
    assert isinstance(open_body["last_validate_ts"], float)
    authed = c.get("/ready", headers=_auth()).json()
    assert authed["model_id"] == BGE_MODEL and authed["dimensions"] == 2
    assert c.get("/health").json() == {"status": "ok"}
    assert c.get("/health", headers=_auth()).json() == {
        "status": "ok", "model_keys": [BGE_MODEL]}
    print("\nVERIFIED I09: ready/health gating exact (no inventory leak unauth)")


@needs_embd
def test_i10_explicit_pin_and_alias_serve_qwen_alias_404(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    manager, _ = _ready_manager(monkeypatch, tmp_path)
    c = TestClient(_app(manager))
    ok = c.post("/v1/embeddings", json={"model": BGE_MODEL, "input": ["x"]},
                headers=_auth())
    assert ok.status_code == 200, ok.text  # explicit pin wins
    alias = c.post("/v1/embeddings", json={"model": "platform-default",
                                           "input": ["x"]}, headers=_auth())
    assert alias.status_code == 200, alias.text  # alias resolves to active
    # Legacy path: active id + alias serve; dropped qwen alias 404s w/ hint.
    leg = c.post("/v1/embed", json={"model_key": BGE_MODEL, "inputs": ["x"]},
                 headers=_auth())
    assert leg.status_code == 200 and leg.headers.get("Deprecation") == "true"
    q = c.post("/v1/embed", json={"model_key": QWEN_ALIAS, "inputs": ["x"]},
               headers=_auth())
    assert q.status_code == 404, q.text
    assert BGE_MODEL in q.text, q.text[:200]  # hint names the serving model
    print("\nVERIFIED I10: explicit pin + alias serve; qwen alias 404s w/ hint")
