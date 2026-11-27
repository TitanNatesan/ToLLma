"""P0.2 + P0.4 live embedding verification (NOT hermetic).

Run (from backend/):
  set -a; source ~/.tollms-live-keys.env; set +a
  TOLLMS_TEST_DB=tollms_test_emb VALKEY_DB=13 POSTGRES_HOST=localhost \\
  VALKEY_HOST=localhost QDRANT_URL=http://172.19.0.5:6333 \\
  .venv/bin/pytest tests/test_live_embedding_verify.py -s

Costs: OpenWebUI nomic (bulk, free/self-hosted) + fastembed (local, free);
paid providers ONE small probe each (openai text-embedding-3-small, gemini
text-embedding-004 [*retired 404*] / gemini-embedding-001, bedrock
titan-embed-text-v1 [*IAM-denied, no spend*]). Keys come from the environment
only; this file never prints, logs, or hardcodes key material.

Sections:
  A. OpenWebUI discovery + embedding contract (dims, determinism, auth,
     input shapes, errors, dims consistency, timeout).
  B. Paid one-shot probes (openai / gemini / bedrock).
  C. External registry row (owner scope) + KB pin with embd unreachable
     (pin path never calls embd; retrieval fail-closes, pin intact).
  D. embd service in-process with the REAL OpenWebUI adapter (models/health/
     ready/embed, batch fail-closed) + internal-vs-external latency on the
     same dataset (latency/behavior only, never vector-value comparison).
  E. Dimension flexibility: 768 vs 384 spaces stay isolated in Qdrant;
     identity immutable once mapped (migration path, PG-level).

Live-only tests SKIP (BLOCKED verdict) when their dependency is missing;
PG-only tests (section C core, E migration) always run.
"""

import asyncio
import json
import math
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

# embd/ lives outside backend/src; import it by path (tests-only seam).
_REPO = Path(__file__).resolve().parents[2]
_EMBD_SRC = str(_REPO / "embd" / "src")
if _EMBD_SRC not in sys.path:
    sys.path.insert(0, _EMBD_SRC)

OW_BASE = os.environ.get("OPENWEBUI_BASE_URL", "").rstrip("/")
OW_KEY = os.environ.get("OPENWEBUI_API_KEY", "")
NOMIC = "nomic-embed-text:latest"
NOMIC_DIMS = 768

QDRANT = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")
LIVE_PY = "/tmp/opencode/venv-live/bin/python"
CACHE_DIR = "/tmp/fastembed_cache"
BGE_SMALL = "BAAI/bge-small-en-v1.5"  # 384d local fastembed


def _ow(method: str, path: str, body: dict | None = None,
        key: str | None = None, timeout: float = 60.0):
    """Raw OpenWebUI call. Returns (status, payload, ms). Never logs the key."""
    key = OW_KEY if key is None else key
    data = json.dumps(body or {}).encode() if body is not None else None
    req = urllib.request.Request(
        OW_BASE + path, data=data,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"}, method=method)
    import time as _t
    start = _t.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), (_t.monotonic() - start) * 1000
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:400].decode(errors="replace"), \
            (_t.monotonic() - start) * 1000


def _vecs(payload) -> list:
    assert isinstance(payload, dict) and payload.get("data"), payload
    return [item["embedding"] for item in payload["data"]]


needs_ow = pytest.mark.skipif(
    not (OW_BASE and OW_KEY), reason="BLOCKED: no OpenWebUI live keys")


# --- A. OpenWebUI discovery + contract --------------------------------------

@needs_ow
def test_a1_discovery_lists_nomic_embed() -> None:
    req = urllib.request.Request(
        OW_BASE + "/models", headers={"Authorization": f"Bearer {OW_KEY}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read())
    ids = [m["id"] for m in data.get("data", [])]
    print(f"\nLIVE discovery: {len(ids)} models on OpenWebUI")
    assert NOMIC in ids, f"{NOMIC} missing from {ids}"
    print(f"VERIFIED A1: embedding model id={NOMIC}")


@needs_ow
def test_a2_single_embed_contract() -> None:
    s, payload, ms = _ow("POST", "/v1/embeddings",
                         {"model": NOMIC, "input": ["hello world"]})
    assert s == 200, payload
    (v,) = _vecs(payload)
    assert len(v) == NOMIC_DIMS
    assert all(math.isfinite(x) for x in v)
    norm = math.sqrt(sum(x * x for x in v))
    s2, payload2, _ = _ow("POST", "/v1/embeddings",
                          {"model": NOMIC, "input": ["hello world"]})
    assert s2 == 200 and payload2["data"][0]["embedding"] == v  # deterministic
    print(f"\nVERIFIED A2: dims={len(v)} finite maxabsdiff=0.0 "
          f"norm={norm:.2f} (unnormalized) latency={ms:.0f}ms")


@needs_ow
def test_a3_dims_consistent_across_requests() -> None:
    texts = ["short", "a medium sentence about toll bridges",
             "unicode hello world"]
    dims = set()
    for t in texts:
        s, payload, _ = _ow("POST", "/v1/embeddings",
                            {"model": NOMIC, "input": [t]})
        assert s == 200, payload
        dims.add(len(payload["data"][0]["embedding"]))
    assert dims == {NOMIC_DIMS}, dims
    print(f"\nVERIFIED A3: dims consistent {dims} across {len(texts)} requests")


@needs_ow
@pytest.mark.skip(reason="obsolete: remote embd adapters removed in 498de83 (local-only embd); backend OpenAI-embeddings live coverage is test_b1_openai_1536")
def test_a4_batch_input_returns_one_vector_adapter_fails_closed() -> None:
    """Provider limitation: N>1 inputs -> exactly 1 vector back.

    The OpenAICompatible adapter must refuse this (count mismatch) rather
    than silently misalign; pinned here at the adapter level.
    """
    s, payload, _ = _ow("POST", "/v1/embeddings",
                        {"model": NOMIC, "input": ["alpha", "beta", "gamma"]})
    assert s == 200, payload
    assert len(payload.get("data", [])) == 1  # provider limitation, not a batch
    print("\nLIVE A4: provider returned n=1 vectors for 3 inputs (batch unsupported)")

    from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter
    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url=f"{OW_BASE}/v1", api_key=OW_KEY)
    with pytest.raises(Exception):  # noqa: B017 - any normalized EmbeddingError
        asyncio.run(adapter.embed(["alpha", "beta"], model=NOMIC))
    print("VERIFIED A4: adapter fail-closed on batch>1 (no silent misalignment)")


@needs_ow
@pytest.mark.skip(reason="obsolete: remote embd adapters removed in 498de83 (local-only embd); backend OpenAI-embeddings live coverage is test_b1_openai_1536")
def test_a5_empty_inputs_fail_closed() -> None:
    from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter
    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url=f"{OW_BASE}/v1", api_key=OW_KEY)
    s, payload, _ = _ow("POST", "/v1/embeddings", {"model": NOMIC, "input": []})
    assert s == 200 and payload["data"][0]["embedding"] == []
    print("LIVE A5a: empty list -> 200 with empty embedding [] (dims 0)")
    assert asyncio.run(adapter.embed([], model=NOMIC)) == []  # vacuous, no call
    from embd.api.service import InMemoryRegistry
    from embd.engine.service import EmbeddingService
    engine = EmbeddingService(
        InMemoryRegistry([{"model_key": NOMIC, "dimensions": NOMIC_DIMS}]),
        lambda row: adapter, NOMIC)
    with pytest.raises(Exception):  # noqa: B017 - engine: "no inputs to embed"
        asyncio.run(engine.embed_texts([]))
    s, payload, _ = _ow("POST", "/v1/embeddings", {"model": NOMIC, "input": [""]})
    assert s == 200 and len(payload["data"][0]["embedding"]) == 0
    print("LIVE A5b: empty string -> dims-0 vector")
    with pytest.raises(Exception):  # noqa: B017
        asyncio.run(adapter.embed([""], model=NOMIC))
    print("VERIFIED A5: adapter fail-closed on dims-0 provider vectors")


@needs_ow
def test_a6_auth_rejected_without_valid_key() -> None:
    s, _, _ = _ow("POST", "/v1/embeddings",
                  {"model": NOMIC, "input": ["x"]}, key="bad-key")
    assert s == 401, s
    req = urllib.request.Request(
        OW_BASE + "/v1/embeddings",
        data=json.dumps({"model": NOMIC, "input": ["x"]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20):
            raise AssertionError("anonymous embed unexpectedly allowed")
    except urllib.error.HTTPError as e:
        assert e.code == 401, e.code
    print("\nVERIFIED A6: bad-key 401 + anonymous 401")


@needs_ow
def test_a7_unknown_model_is_provider_500_mapped_unavailable() -> None:
    s, payload, _ = _ow("POST", "/v1/embeddings",
                        {"model": "no-such-model-xyz", "input": ["x"]})
    assert s == 500, (s, payload)  # provider reports 500, NOT 404
    from tollms.services.embeddings.errors import (
        EmbeddingModelUnavailableError, normalize_embedding_error)
    err = normalize_embedding_error(
        RuntimeError(f"provider error 500: {payload}"[:300]))
    assert isinstance(err, EmbeddingModelUnavailableError)
    print("\nVERIFIED A7: unknown model -> provider 500 -> "
          "EmbeddingModelUnavailableError (fail-closed)")


@needs_ow
def test_a8_large_input_rejected_by_provider() -> None:
    big = "lorem ipsum dolor sit amet " * 2000  # ~54k chars
    s, payload, ms = _ow("POST", "/v1/embeddings",
                         {"model": NOMIC, "input": [big]})
    assert s == 500 and "context length" in str(payload), (s, str(payload)[:150])
    print(f"\nVERIFIED A8: 54k-char input -> provider 500 "
          f"(context length, {ms:.0f}ms)")


@needs_ow
def test_a9_client_timeout_surfaces() -> None:
    try:
        _ow("POST", "/v1/embeddings",
            {"model": NOMIC, "input": ["timeout probe"]}, timeout=0.001)
        raise AssertionError("1ms timeout unexpectedly succeeded")
    except Exception as exc:  # noqa: BLE001 - timeout type varies by stack
        assert "tim" in str(exc).lower(), str(exc)[:120]
    from tollms.services.embeddings.errors import normalize_embedding_error
    err = normalize_embedding_error(TimeoutError("timed out"))
    assert err.code.value == "TIMEOUT"
    print("\nVERIFIED A9: 1ms timeout -> transport error -> TIMEOUT taxonomy")


# --- B. Paid one-shot probes --------------------------------------------------

def test_b1_openai_1536() -> None:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        pytest.skip("BLOCKED: no OPENAI_API_KEY")
    req = urllib.request.Request(
        "https://api.openai.com/v1/embeddings",
        data=json.dumps({"model": "text-embedding-3-small",
                         "input": ["paid probe: toll bridge alpha"]}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read())
    (v,) = [d["embedding"] for d in payload["data"]]
    norm = math.sqrt(sum(x * x for x in v))
    assert len(v) == 1536 and all(math.isfinite(x) for x in v)
    print(f"\nVERIFIED B1: openai text-embedding-3-small dims=1536 "
          f"norm={norm:.3f} (normalized)")


def test_b2_gemini_004_retired_001_verified() -> None:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        pytest.skip("BLOCKED: no GEMINI_API_KEY")

    def _gemini(model: str):
        body = {"content": {"parts": [{"text": "paid probe: toll bridge alpha"}]}}
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:embedContent?key={key}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, e.read()[:300].decode(errors="replace")

    s, payload = _gemini("text-embedding-004")
    if s == 404:
        print(f"\nBLOCKED B2a: gemini text-embedding-004 retired "
              f"(API 404 NOT_FOUND, {str(payload)[:80]})")
    else:
        print(f"\nLIVE B2a: text-embedding-004 unexpectedly alive: {s}")
    s, payload = _gemini("gemini-embedding-001")
    assert s == 200, payload
    v = payload["embedding"]["values"]
    norm = math.sqrt(sum(x * x for x in v))
    assert len(v) == 3072 and all(math.isfinite(x) for x in v)
    print(f"VERIFIED B2b: gemini gemini-embedding-001 dims=3072 "
          f"norm={norm:.3f} (normalized)")


def test_b3_bedrock_titan_iam_blocked() -> None:
    if not (os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY")):
        pytest.skip("BLOCKED: no AWS credentials")
    boto3 = pytest.importorskip("boto3")
    import botocore.exceptions
    client = boto3.client("bedrock-runtime",
                          region_name=os.environ.get("AWS_REGION", "us-east-1"))
    try:
        resp = client.invoke_model(
            modelId="amazon.titan-embed-text-v1",
            body=json.dumps({"inputText": "paid probe: toll bridge alpha"}))
        v = json.loads(resp["body"].read())["embedding"]
        assert len(v) == 1536
        print(f"\nVERIFIED B3: bedrock titan-embed-text-v1 dims={len(v)}")
    except botocore.exceptions.ClientError as e:
        assert "AccessDenied" in str(e), str(e)[:200]
        pytest.skip(f"BLOCKED B3: bedrock IAM denies InvokeModel "
                    f"(no identity policy allows it): {str(e)[:120]}")


# --- C. External row + KB pin with embd unreachable ----------------------------

PW = "Password123"


def _uid(client) -> uuid.UUID:
    return uuid.UUID(client.get("/auth/me").json()["id"])


def _provider(client, name: str = "emb-ext") -> str:
    r = client.post("/api/v1/providers", json={
        "name": name, "provider_type": "CUSTOM",
        "credentials": {"base_url": "http://mock", "api_key": "k"}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _secret(client, material: str, name: str = "emb-key") -> str:
    r = client.post("/api/v1/secrets", json={
        "name": name, "kind": "provider", "material": material})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_c1_external_row_kb_pin_without_embd(client, user_factory,
                                             monkeypatch) -> None:
    """Pin path never calls embd: with EMBD_URL dead, row + KB still 201."""
    monkeypatch.setenv("EMBD_URL", "http://127.0.0.1:9")
    user_factory("ext@tollma.ai")
    uid = _uid(client)
    pid = _provider(client)
    sid = _secret(client, os.environ.get("OPENWEBUI_API_KEY", "sk-test-anchor"))
    r = client.post("/api/v1/embedding-models", json={
        "model_key": f"nomic-ext-{uuid.uuid4().hex[:6]}", "provider": "external",
        "dimensions": NOMIC_DIMS, "status": "active",
        "owner_user_id": str(uid), "provider_id": pid,
        "credential_secret_id": sid})
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["provider"] == "external" and row["dimensions"] == NOMIC_DIMS
    r = client.post("/api/v1/kb", json={
        "name": f"kb-{uuid.uuid4().hex[:6]}",
        "embedding_model_id": row["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    assert kb["embedding_model_id"] == row["id"]
    got = client.get(f"/api/v1/kb/{kb['id']}")
    assert got.status_code == 200 and got.json()["embedding_model_id"] == row["id"]
    print(f"\nVERIFIED C1: external row {row['model_key']} dims=768 -> "
          f"KB pin {kb['id']} with EMBD_URL dead (no embd call in pin path)")


def test_c2_retrieve_fail_closed_dead_embd(client, db, user_factory,
                                           monkeypatch) -> None:
    """Retrieval with dead embd fail-closes (502/503); the pin is intact."""
    import uuid as _uuid

    from tollms.models.kb import KbChunk, KbDocument

    # Dead-embd simulation must shadow BOTH vars: the container sets the
    # canonical EMBEDDING_BASE_URL (precedence in EmbdClient._base_url), so
    # EMBD_URL alone no longer diverts the client (precedent:
    # test_rag_local_pipeline.py pins EMBEDDING_BASE_URL the same way).
    monkeypatch.setenv("EMBD_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://127.0.0.1:9")
    user_factory("ext2@tollma.ai")
    uid = _uid(client)
    pid = _provider(client, name="emb-ext2")
    sid = _secret(client, "sk-anchor-2", name="emb-key2")
    r = client.post("/api/v1/embedding-models", json={
        "model_key": f"nomic-ext2-{_uuid.uuid4().hex[:6]}", "provider": "external",
        "dimensions": NOMIC_DIMS, "status": "active",
        "owner_user_id": str(uid), "provider_id": pid,
        "credential_secret_id": sid})
    assert r.status_code == 201, r.text
    kb_id = client.post("/api/v1/kb", json={
        "name": f"kb-{_uuid.uuid4().hex[:6]}",
        "embedding_model_id": r.json()["id"]}).json()["id"]
    doc = KbDocument(kb_id=_uuid.UUID(kb_id), filename="d.txt",
                     mime="text/plain", size_bytes=1, storage_uri="kb://seed",
                     content_hash=_uuid.uuid4().hex, version_no=1, status="ready")
    db.add(doc)
    db.flush()
    db.add(KbChunk(doc_id=doc.id, chunk_no=0, chars="toll bridge alpha",
                   token_count=3))
    db.commit()

    resp = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                       json={"query": "toll bridge alpha"})
    assert resp.status_code in (502, 503), resp.text
    assert client.get(f"/api/v1/kb/{kb_id}").json()["embedding_model_id"] \
        == r.json()["id"]
    print(f"\nVERIFIED C2: dead embd -> retrieve-test {resp.status_code} "
          f"(fail-closed), KB pin intact")


def test_c3_identity_immutable_once_mapped(client, db, user_factory) -> None:
    """Dims/security identity freezes once mappings exist (migration path)."""
    from tests.conftest import seed_kb_chunk_id
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.models.embedding_mappings import KbChunkEmbedding

    user_factory("mig@tollma.ai")
    uid = _uid(client)
    pid = _provider(client, name="emb-mig")
    sid = _secret(client, "sk-anchor-3", name="emb-key3")
    row = client.post("/api/v1/embedding-models", json={
        "model_key": f"frozen-{uuid.uuid4().hex[:6]}", "provider": "external",
        "dimensions": NOMIC_DIMS, "status": "active",
        "owner_user_id": str(uid), "provider_id": pid,
        "credential_secret_id": sid}).json()
    chunk_id = seed_kb_chunk_id(db, uuid.UUID(row["id"]))
    prow = MH.queue_mapping(db, KbChunkEmbedding, ref_id=chunk_id,
                            model_id=uuid.UUID(row["id"]),
                            collection_name="kb_chunks__frozen")
    MH.mark_indexed(db, prow)
    db.commit()
    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"dimensions": 384})
    assert r.status_code == 409, r.text
    print("\nVERIFIED C3: dims patch on mapped model -> 409 "
          "(dual-write/cutover is the migration path)")


# --- D. embd service with the REAL OpenWebUI adapter ----------------------------

def _embd_app():
    from embd.api.app import create_embd_app
    from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter

    def factory(row):
        return OpenAICompatibleEmbeddingAdapter(
            base_url=f"{OW_BASE}/v1", api_key=OW_KEY)

    return create_embd_app(
        rows=[{"model_key": NOMIC, "provider": "external",
               "dimensions": NOMIC_DIMS, "metric": "cosine",
               "modalities": ["text"], "normalize": False,
               "version": "1", "is_active": True}],
        token="live-probe-token", platform_default=NOMIC,
        adapter_factory=factory)


@needs_ow
@pytest.mark.skip(reason="obsolete: _embd_app factory injection removed in 498de83 (local-only embd)")
def test_d1_embd_models_health_ready() -> None:
    from fastapi.testclient import TestClient

    app = _embd_app()
    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"  # open liveness
    authed = {"Authorization": "Bearer live-probe-token"}
    models = c.get("/v1/models", headers=authed).json()
    assert any(m["model_key"] == NOMIC and m["dimensions"] == NOMIC_DIMS
               for m in models), models
    ready = c.get("/ready", headers=authed)
    assert ready.status_code == 200 and ready.json()["ready"] is True
    print(f"\nVERIFIED D1: embd /v1/models reports {NOMIC} dims={NOMIC_DIMS}; "
          f"/ready=true (adapter-backed, real deployment)")


@needs_ow
@pytest.mark.skip(reason="obsolete: _embd_app factory injection removed in 498de83 (local-only embd)")
def test_d2_embd_embed_roundtrip_and_batch_fail_closed() -> None:
    from fastapi.testclient import TestClient

    c = TestClient(_embd_app())
    authed = {"Authorization": "Bearer live-probe-token"}
    r = c.post("/v1/embed", headers=authed,
               json={"model_key": NOMIC, "inputs": ["toll bridge alpha"],
                     "kind": "query"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dimensions"] == NOMIC_DIMS and len(body["embeddings"][0]) == 768
    print(f"\nVERIFIED D2a: embd POST /v1/embed single -> dims={body['dimensions']}")
    r = c.post("/v1/embed", headers=authed,
               json={"model_key": NOMIC, "inputs": ["a", "b"], "kind": "document"})
    assert r.status_code in (500, 502), r.text  # provider 1-for-2, never 200
    r = c.post("/v1/embed", headers=authed,
               json={"model_key": "no-such-key", "inputs": ["a"]})
    assert r.status_code == 404, r.text
    print("VERIFIED D2b: batch-of-2 -> fail-closed (never 200); "
          "unknown key -> 404")


@needs_ow
@pytest.mark.skip(reason="obsolete: remote embd adapter removed in 498de83 (local-only embd)")
def test_d3_internal_vs_external_same_dataset() -> None:
    """Same 5 texts: local fastembed-384 vs OpenWebUI nomic-768.

    Compares latency + retrieval behavior only (top-1 agreement on an
    obvious query). Vector values are never compared as semantic proof.
    """
    import json as _json
    import subprocess

    if not (os.path.exists(LIVE_PY) and os.path.isdir(CACHE_DIR)):
        pytest.skip("BLOCKED: no fastembed venv/cache")
    texts = ["toll bridge alpha crossing the wide river channel",
             "harbor bravo lighthouse beacon at midnight",
             "tunnel gamma maintenance schedule",
             "ferry delta timetable weekend service",
             "toll plaza alpha rates for heavy trucks"]
    payload = _json.dumps({"texts": texts, "model": BGE_SMALL})
    code = ("import json,sys; from fastembed import TextEmbedding; "
            "p=json.load(sys.stdin); e=TextEmbedding(p['model']); "
            "print(json.dumps([list(map(float,v)) for v in e.embed(p['texts'])]))")
    env = dict(os.environ, FASTEMBED_CACHE_DIR=CACHE_DIR)
    import time as _t
    start = _t.monotonic()
    proc = subprocess.run([LIVE_PY, "-c", code], input=payload,
                          capture_output=True, text=True, env=env, timeout=600)
    assert proc.returncode == 0, proc.stderr[-400:]
    internal = _json.loads(proc.stdout)
    internal_ms = (_t.monotonic() - start) * 1000
    assert all(len(v) == 384 for v in internal)

    from embd.engine.adapters import OpenAICompatibleEmbeddingAdapter
    adapter = OpenAICompatibleEmbeddingAdapter(
        base_url=f"{OW_BASE}/v1", api_key=OW_KEY)
    external, ext_ms = [], 0.0
    for t in texts:  # one input per call: provider batch is unsupported (A4)
        s = _t.monotonic()
        (vec,) = asyncio.run(adapter.embed([t], model=NOMIC))
        ext_ms += (_t.monotonic() - s) * 1000
        external.append(vec)
    assert all(len(v) == NOMIC_DIMS for v in external)

    def cos(a, b):
        return sum(x * y for x, y in zip(a, b)) / (
            math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))

    async def _q(txt):
        return (await adapter.embed([txt], model=NOMIC))[0]
    q_ext = asyncio.run(_q("toll bridge alpha river crossing"))
    ranks_ext = sorted(range(5), key=lambda i: cos(q_ext, external[i]),
                       reverse=True)
    q_payload = _json.dumps(
        {"texts": ["toll bridge alpha river crossing"], "model": BGE_SMALL})
    proc = subprocess.run([LIVE_PY, "-c", code], input=q_payload,
                          capture_output=True, text=True, env=env, timeout=600)
    q_int = _json.loads(proc.stdout)[0]
    ranks_int = sorted(range(5), key=lambda i: cos(q_int, internal[i]),
                       reverse=True)
    print(f"\nLIVE D3: internal bge-small-384 batch5={internal_ms:.0f}ms; "
          f"external nomic-768 5x1={ext_ms:.0f}ms")
    print(f"LIVE D3: top1 internal=text{ranks_int[0]} "
          f"external=text{ranks_ext[0]} (expect 0 or 4: bridge/toll texts)")
    assert ranks_int[0] in (0, 4) and ranks_ext[0] in (0, 4)
    print("VERIFIED D3: both spaces rank a bridge/toll passage top-1 "
          "(behavioral agreement, no vector comparison)")


# --- E. Dimension flexibility ---------------------------------------------------

def _qdrant_reachable() -> bool:
    import httpx
    try:
        return httpx.Client(timeout=5.0).get(f"{QDRANT}/healthz").status_code == 200
    except Exception:
        return False


@needs_ow
def test_e1_two_spaces_isolated_in_qdrant() -> None:
    """768 (OW nomic) + 384 (fastembed) collections coexist; never mix."""
    import httpx
    from types import SimpleNamespace

    if not _qdrant_reachable():
        pytest.skip(f"BLOCKED: qdrant unreachable at {QDRANT}")
    if not (os.path.exists(LIVE_PY) and os.path.isdir(CACHE_DIR)):
        pytest.skip("BLOCKED: no fastembed venv/cache")
    from tollms.services.kb.qdrant_store import HttpQdrantStore, check_space

    tag = uuid.uuid4().hex[:8]
    m768 = SimpleNamespace(model_key=f"nomic768{tag}", dimensions=768,
                           metric="cosine")
    m384 = SimpleNamespace(model_key=f"bge384{tag}", dimensions=384,
                           metric="cosine")
    store = HttpQdrantStore(base_url=QDRANT)
    c768 = store.ensure_collection(m768)
    c384 = store.ensure_collection(m384)
    try:
        cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{c768}")
        assert cfg.json()["result"]["config"]["params"]["vectors"]["size"] == 768
        cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{c384}")
        assert cfg.json()["result"]["config"]["params"]["vectors"]["size"] == 384

        import json as _json
        import subprocess
        env = dict(os.environ, FASTEMBED_CACHE_DIR=CACHE_DIR)
        code = ("import json,sys; from fastembed import TextEmbedding; "
                "p=json.load(sys.stdin); e=TextEmbedding(p['model']); "
                "print(json.dumps([list(map(float,v)) for v in e.embed(p['texts'])]))")
        proc = subprocess.run(
            [LIVE_PY, "-c", code],
            input=_json.dumps({"texts": ["bridge alpha"], "model": BGE_SMALL}),
            capture_output=True, text=True, env=env, timeout=600)
        v384 = _json.loads(proc.stdout)[0]
        _, payload, _ = _ow("POST", "/v1/embeddings",
                            {"model": NOMIC, "input": ["bridge alpha"]})
        v768 = payload["data"][0]["embedding"]

        async def _run():
            await store.upsert(c768, [{"id": str(uuid.uuid4()), "vector": v768,
                                       "payload": {"org_id": "", "user_id": "u",
                                                   "kb_id": "k", "doc_id": "d",
                                                   "chunk_id": "c0",
                                                   "embedding_model_id": m768.model_key}}])
            await store.upsert(c384, [{"id": str(uuid.uuid4()), "vector": v384,
                                       "payload": {"org_id": "", "user_id": "u",
                                                   "kb_id": "k", "doc_id": "d",
                                                   "chunk_id": "c1",
                                                   "embedding_model_id": m384.model_key}}])
            return await store.search(
                c384, v768, model=m384, tenant={"user_id": "u", "org_id": ""},
                allowed_ids={"c1"}, top_k=5)

        # check_space pins the write/query path hermetically (no Qdrant needed):
        with pytest.raises(Exception):  # noqa: B017 - ValidationError 422
            check_space(c384, m384, v768)
        with pytest.raises(Exception):  # noqa: B017
            asyncio.run(_run())  # cross-space search refuses
        print(f"\nVERIFIED E1: {c768}(768) + {c384}(384) coexist; "
              f"768-vector into 384 space refused (422, never mixed)")
    finally:
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{c768}")
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{c384}")


def test_e2_migration_path_pg_only(client, db, user_factory) -> None:
    """384 -> 768 migration: start, backfill counts, cutover, rollback, retire."""
    import uuid as _uuid

    from sqlalchemy import func, select
    from tollms.api.kb import service as kb_service
    from tollms.api.kb.schemas import MigrationStartIn
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.services.embedding_mappings import mapping as MH

    user_factory("dimmig@tollma.ai")
    uid = _uid(client)
    pid = _provider(client, name="emb-dim")
    sid = _secret(client, "sk-dim", name="emb-dimkey")

    def _row(key, dims):
        r = client.post("/api/v1/embedding-models", json={
            "model_key": key, "provider": "external", "dimensions": dims,
            "status": "active", "owner_user_id": str(uid), "provider_id": pid,
            "credential_secret_id": sid})
        assert r.status_code == 201, r.text
        return r.json()

    tag = _uuid.uuid4().hex[:6]
    old, new = _row(f"old384-{tag}", 384), _row(f"new768-{tag}", 768)
    kb_id = _uuid.UUID(client.post("/api/v1/kb", json={
        "name": f"kb-{tag}", "embedding_model_id": old["id"]}).json()["id"])
    doc = KbDocument(kb_id=kb_id, filename="d.txt", mime="text/plain",
                     size_bytes=1, storage_uri="kb://seed",
                     content_hash=_uuid.uuid4().hex, version_no=1, status="ready")
    db.add(doc)
    db.flush()
    chunks = [KbChunk(doc_id=doc.id, chunk_no=i, chars=f"passage {i}",
                      token_count=2) for i in range(2)]
    db.add_all(chunks)
    db.commit()

    mig = kb_service.start_migration(
        db, kb_id, MigrationStartIn(to_model_id=_uuid.UUID(new["id"])), uid)
    assert mig["state"] == "in_progress" and mig["dual_write"] is True
    for c in chunks:  # simulate target-space backfill (PG rows -> indexed)
        prow = MH.queue_mapping(db, KbChunkEmbedding, ref_id=c.id,
                                model_id=_uuid.UUID(new["id"]),
                                collection_name=f"kb_chunks__{new['model_key']}")
        MH.mark_indexed(db, prow)
    db.commit()
    cut = kb_service.cutover_migration(db, kb_id, uid)
    assert cut["state"] == "cut_over"
    assert client.get(f"/api/v1/kb/{kb_id}").json()["embedding_model_id"] \
        == new["id"]
    stale = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.embedding_model_id == _uuid.UUID(old["id"]),
        KbChunkEmbedding.indexing_status == "stale"))
    assert stale == 0  # old space had no indexed rows; nothing to stale
    rb = kb_service.rollback_migration(db, kb_id, uid)
    assert rb["state"] == "rolled_back"
    assert client.get(f"/api/v1/kb/{kb_id}").json()["embedding_model_id"] \
        == old["id"]
    ret = kb_service.retire_migration(db, kb_id, uid)
    assert ret["state"] == "retired"
    print(f"\nVERIFIED E2: 384->768 migration in_progress -> cut_over -> "
          f"rolled_back -> retired (read pin followed each state)")
