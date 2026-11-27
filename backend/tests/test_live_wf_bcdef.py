"""Live workflows B-F (backend only) + P0.6 extras.

Run INSIDE compose backend (embd + Qdrant resolve over compose DNS)::

  set -a; source ~/.tollms-live-keys.env; set +a
  docker compose exec \\
    -e TOLLMS_TEST_DB=tollms_test_wf -e VALKEY_DB=12 \\
    -e OPENWEBUI_BASE_URL=$OPENWEBUI_BASE_URL \\
    -e OPENWEBUI_API_KEY=$OPENWEBUI_API_KEY \\
    backend python -m pytest tests/test_live_wf_bcdef.py -s -q

Isolated DB (tollms_test_wf) + Valkey DB 12. Qdrant compose service
(http://qdrant:6333 in-container, override QDRANT_URL for host runs).
OpenWebUI creds ONLY from env; this file never prints key material
(only latencies, dims, counts, statuses).

Costs: short prompts only. ~4 OWUI embeds (B) + ~4 embd embeds (C)
+ ~3 native embeds (D) + 3 gpt-oss:20b chats (E) + 2 gpt-oss:20b chats (F).

Verdicts per workflow: VERIFIED (live) / PLUMBING-ONLY (mock transport or
synthetic vectors, labelled) / BLOCKED (infra missing, skip) / FAILED.
"""
import asyncio
import hashlib
import io
import json
import os
import subprocess
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select

QDRANT = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
OW_BASE = os.environ.get("OPENWEBUI_BASE_URL", "").rstrip("/")
OW_KEY = os.environ.get("OPENWEBUI_API_KEY", "")
CHAT_MODEL = "gpt-oss:20b"
NOMIC = "nomic-embed-text:latest"
NOMIC_DIMS = 768
# Local platform embedding (real infra): Qwen3-VL-Embedding-2B, 2048d.
# NOMIC_* above stays for the OpenWebUI-gated probes (B/E/F), which SKIP
# without live OpenWebUI creds and never touch the local service.
QWEN = "qwen3-vl-embedding-2b"  # dropped legacy alias: 404 + hint (never served)
QWEN_DIMS = 2048
# Live platform space (bge-small 384d): backend registry key (Qdrant-safe) maps
# via deployment_ref to embd raw id BAAI/bge-small-en-v1.5. C/D run live here.
BGE_KEY = "baai-bge-small-en-v1.5"
BGE_DEPLOY = "BAAI/bge-small-en-v1.5"
BGE_DIMS = 384
LIVE_PY = "/tmp/opencode/venv-live/bin/python"
CACHE_DIR = "/tmp/fastembed_cache"
BGE_SMALL = "BAAI/bge-small-en-v1.5"  # 384d local fastembed (host only)


def _ow_ok() -> str | None:
    if not (OW_BASE and OW_KEY):
        return "no OPENWEBUI_BASE_URL/API_KEY"
    return None


def _qdrant_ok() -> str | None:
    try:
        r = httpx.Client(timeout=5.0).get(f"{QDRANT}/collections")
        if r.status_code != 200:
            return f"qdrant status {r.status_code}"
    except Exception as exc:
        return f"qdrant unreachable at {QDRANT}: {exc}"
    return None


def _embd_ready() -> tuple[bool, str]:
    try:
        from tollms.services.embeddings.client import EmbdClient
        out = asyncio.run(EmbdClient().ready())
        ready = bool(out.get("ready")) if isinstance(out, dict) else False
        return ready, "" if ready else f"embd not ready: {str(out)[:120]}"
    except Exception as exc:
        return False, f"embd unreachable: {exc}"


def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _live_dims(model_key: str) -> int:
    """Dims of whatever embd serves now (never a hardcoded default)."""
    from tollms.services.embeddings.client import EmbdClient
    out = asyncio.run(EmbdClient().embed_texts(model_key, ["ok"],
                                               kind="query"))
    dims = out.get("dimensions")
    assert isinstance(dims, int), out
    return dims


def _platform_model(client, db, uid: str, key: str, dims: int,
                    deploy: str | None = None) -> dict:
    _promote_admin(db, uid)
    body: dict = {"model_key": key, "provider": "local",
                  "dimensions": dims, "status": "active"}
    if deploy is not None:
        body["deployment_ref"] = deploy
    elif key == BGE_KEY:
        body["deployment_ref"] = BGE_DEPLOY
    r = client.post("/api/v1/embedding-models", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _ow_provider_model(client, user_factory, tag: str):
    """Live OpenWebUI provider + chat model + embeddings model rows."""
    user_factory(email=f"wf-{tag}@tollma.ai")
    r = client.post("/api/v1/providers", json={
        "name": f"wf-owui-{tag}", "provider_type": "CUSTOM",
        "credentials": {"base_url": OW_BASE, "api_key": OW_KEY}})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = client.post("/api/v1/models", json={
        "provider_id": pid, "model_id": CHAT_MODEL, "name": CHAT_MODEL,
        "endpoint_type": "chat_completions", "supports_streaming": True})
    assert r.status_code == 201, r.text
    chat_mid = r.json()["id"]
    r = client.post("/api/v1/models", json={
        "provider_id": pid, "model_id": NOMIC, "name": NOMIC,
        "endpoint_type": "embeddings", "supports_embeddings": True})
    assert r.status_code == 201, r.text
    emb_mid = r.json()["id"]
    return pid, chat_mid, emb_mid


def _ow_adapter(pid: str, emb_mid: str, db):
    """Gateway adapter bound to the live OpenWebUI provider rows."""
    import uuid as _u
    from tollms.api.providers import service as providers_service
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.factory import build_adapter
    provider = db.get(Provider, _u.UUID(pid))
    model = db.get(AIModel, _u.UUID(emb_mid))
    return build_adapter(provider, model,
                         providers_service.decrypted_credentials(provider))


async def _ow_aembed(pid: str, emb_mid: str, db, text: str,
                     kind: str = "document") -> list[float]:
    """REAL single-text embed via the live OpenWebUI gateway adapter."""
    vecs = await _ow_adapter(pid, emb_mid, db).embed([text])
    assert len(vecs) == 1 and len(vecs[0]) == NOMIC_DIMS
    return vecs[0]


def _ow_embed_one(pid: str, emb_mid: str, db, text: str) -> list[float]:
    return asyncio.run(_ow_aembed(pid, emb_mid, db, text))


async def _embd_aembed(model_key: str, text: str,
                       kind: str = "document") -> list[float]:
    """REAL single-text embed via the live in-compose embd service."""
    from tollms.services.embeddings.client import EmbdClient
    out = await EmbdClient().embed(model_key, [text], kind=kind)
    # Dims asserted by callers (BGE 384 live; NOMIC probe falls back).
    assert out.get("dimensions") == len(out.get("embeddings", [[]])[0]), out
    return out["embeddings"][0]


def _embd_embed_one(model_key: str, text: str) -> list[float]:
    return asyncio.run(_embd_aembed(model_key, text))


def _minipdf(pages: list[str]) -> bytes:
    objs: list[bytes] = []
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(pages):
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops = "".join(
            f"BT /F1 12 Tf 72 {720 - n * 16} Td ({line}) Tj ET\n"
            for n, line in enumerate(esc.split("\n")))
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + i * 2} 0 R >>".encode())
        objs.append(f"<< /Length {len(ops.encode())} >>\nstream\n{ops}endstream".encode())
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def _chunk_and_index(db, store, kb_id, owner_tenant: dict, model_key: str,
                     model_uuid: uuid.UUID, texts: list[str],
                     vecs: list[list[float]]):
    """REAL chunk rows + PG mappings + REAL Qdrant upsert. Returns (chunks, coll)."""
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.services.kb import chunking as chunk_engine
    from tollms.services.kb.qdrant_store import collection_name
    doc = db.scalar(select(KbDocument).where(KbDocument.kb_id == uuid.UUID(kb_id)))
    assert doc is not None
    doc.status = "ready"
    model_ns = SimpleNamespace(model_key=model_key, dimensions=len(vecs[0]),
                               metric="cosine")
    coll = store.ensure_collection(model_ns)
    assert coll == collection_name(model_key)
    # one chunk row per text (fixed engine shapes still exercised via 1 probe chunk)
    probe = chunk_engine.chunk_text(
        " ".join(texts),
        chunk_engine.ChunkingConfig(strategy="fixed", size=200, overlap=0),
        doc_id=str(doc.id))
    assert probe, "chunking engine returned nothing"
    rows = [KbChunk(doc_id=doc.id, chunk_no=i, chars=t,
                    token_count=max(1, len(t) // 4)) for i, t in enumerate(texts)]
    db.add_all(rows)
    db.flush()
    maps = [MH.queue_mapping(db, KbChunkEmbedding, ref_id=c.id,
                             model_id=model_uuid, collection_name=coll)
            for c in rows]
    db.commit()
    pts = [{"id": str(m.point_id), "vector": v,
            "payload": {"org_id": owner_tenant["org_id"],
                        "user_id": owner_tenant["user_id"],
                        "kb_id": str(kb_id), "doc_id": str(doc.id),
                        "chunk_id": str(c.id),
                        "embedding_model_id": model_key}}
           for m, c, v in zip(maps, rows, vecs)]
    n = asyncio.run(store.upsert(coll, pts))
    assert n == len(pts)
    for m in maps:
        MH.mark_indexed(db, m)
    db.commit()
    return rows, doc, coll


# --- B: OpenWebUI embedding row -> KB -> upload -> chunk -> Qdrant -> retrieve
def test_wf_b_owui_row_to_retrieval(client, db, user_factory) -> None:
    ow = _ow_ok()
    qb = _qdrant_ok()
    if ow or qb:
        pytest.skip(f"BLOCKED B: {ow or ''} {qb or ''}".strip())
    from tollms.api.kb import service as kb_service
    from tollms.services.kb.qdrant_store import HttpQdrantStore
    tag = uuid.uuid4().hex[:8]
    pid, _, emb_mid = _ow_provider_model(client, user_factory, f"b{tag}")
    me = client.get("/auth/me").json()
    # owned external embedding row (user scope) pinned by the KB
    r = client.post("/api/v1/secrets", json={
        "name": f"b-key-{tag}", "kind": "provider", "material": OW_KEY})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    key = f"wfb{tag}"
    r = client.post("/api/v1/embedding-models", json={
        "model_key": key, "provider": "external", "dimensions": NOMIC_DIMS,
        "status": "active", "owner_user_id": me["id"],
        "provider_id": pid, "credential_secret_id": sid})
    assert r.status_code == 201, r.text
    emb = r.json()
    assert emb["provider"] == "external" and emb["dimensions"] == NOMIC_DIMS
    r = client.post("/api/v1/kb", json={"name": f"wf-b-kb-{tag}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    assert kb["owner_user_id"] == me["id"]  # user-owned
    texts = ["toll bridge alpha crossing the wide river channel",
             "toll plaza alpha rates for heavy trucks at dawn",
             "harbor bravo lighthouse beacon at midnight"]
    body = "\n".join(texts).encode()
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("b.txt", body, "text/plain")})
    assert r.status_code == 202, r.text
    vecs = [_ow_embed_one(pid, emb_mid, db, t) for t in texts]
    assert all(len(v) == NOMIC_DIMS for v in vecs)
    store = HttpQdrantStore(base_url=QDRANT)
    tenant = {"user_id": me["id"], "org_id": ""}
    chunks, doc, coll = _chunk_and_index(
        db, store, kb["id"], tenant, key, uuid.UUID(emb["id"]), texts, vecs)
    async def _q(q: str) -> list[float]:
        return await _ow_aembed(pid, emb_mid, db, q)
    out = kb_service.retrieve_test(
        db, uuid.UUID(kb["id"]), uuid.UUID(me["id"]),
        query="toll bridge alpha river crossing", store=store, embed_query=_q)
    assert out["citations"], "no live citations"
    blob = json.dumps(out["citations"]).lower()
    assert "toll bridge" in blob
    top0 = json.dumps(out["citations"][0]).lower()
    assert "toll" in top0, f"top-1 off-topic: {top0[:160]}"
    assert out["model_key"] == key
    # collection metadata vs PG consistency
    cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{coll}").json()
    assert cfg["result"]["config"]["params"]["vectors"]["size"] == NOMIC_DIMS == emb["dimensions"]
    # authZ negative: stranger sees oracle 404
    user_factory(email=f"b-stranger-{tag}@tollma.ai")
    assert client.get(f"/api/v1/kb/{kb['id']}").status_code == 404
    print(f"\nVERIFIED B live (OpenWebUI row): kb={kb['id']} coll={coll} "
          f"chunks={len(chunks)} citations={len(out['citations'])} model={key}")
    httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{coll}")


# --- C: platform nomic row -> org KB pin -> live embd -> Qdrant -> retrieve
def test_wf_c_embd_orgkb_to_retrieval(client, db, user_factory) -> None:
    qb = _qdrant_ok()
    ready, why = _embd_ready()
    if qb or not ready:
        pytest.skip(f"BLOCKED C: {qb or ''} {'' if ready else why}".strip())
    from tollms.api.kb import service as kb_service
    from tollms.services.kb.qdrant_store import HttpQdrantStore
    tag = uuid.uuid4().hex[:8]
    me = user_factory(email=f"wfc-{tag}@tollma.ai")
    emb = _platform_model(client, db, me["id"], BGE_KEY, BGE_DIMS)
    assert emb["status"] == "active"
    r = client.post("/api/v1/orgs", json={"name": f"wf-c-org-{tag}"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = client.post("/api/v1/kb", json={"name": f"wf-c-kb-{tag}",
                                        "embedding_model_id": emb["id"],
                                        "owner_org_id": oid})
    assert r.status_code == 201, r.text
    kb = r.json()
    assert kb["owner_org_id"] == oid  # org-owned
    texts = ["toll bridge alpha crossing the wide river channel",
             "harbor bravo lighthouse beacon at midnight"]
    body = "\n".join(texts).encode()
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("c.txt", body, "text/plain")})
    assert r.status_code == 202, r.text
    # embd needs no per-test config: server-side internal token, platform key
    vecs = [_embd_embed_one(BGE_DEPLOY, t) for t in texts]
    assert all(len(v) == BGE_DIMS for v in vecs)
    store = HttpQdrantStore(base_url=QDRANT)
    tenant = {"user_id": "", "org_id": oid}
    chunks, doc, coll = _chunk_and_index(
        db, store, kb["id"], tenant, BGE_KEY, uuid.UUID(emb["id"]), texts, vecs)
    async def _q(q: str) -> list[float]:
        return await _embd_aembed(BGE_DEPLOY, q, kind="query")
    out = kb_service.retrieve_test(
        db, uuid.UUID(kb["id"]), uuid.UUID(me["id"]),
        query="toll bridge alpha river", store=store, embed_query=_q)
    assert out["citations"] and out["model_key"] == BGE_KEY
    assert "toll bridge" in json.dumps(out["citations"]).lower()
    cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{coll}").json()
    assert cfg["result"]["config"]["params"]["vectors"]["size"] == BGE_DIMS
    # org stranger (non-member) gets oracle 404
    user_factory(email=f"c-stranger-{tag}@tollma.ai")
    assert client.get(f"/api/v1/kb/{kb['id']}").status_code == 404
    print(f"\nVERIFIED C live (embd {BGE_KEY}): org-kb={kb['id']} coll={coll} "
          f"citations={len(out['citations'])}")
    httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{coll}")


# --- D: scanned -> ocr fail-closed (BLOCKED) + native -> full RAG (live)
def test_wf_d_ocr_blocked_native_rag_live(client, db, user_factory) -> None:
    qb = _qdrant_ok()
    ready, why = _embd_ready()
    if qb or not ready:
        pytest.skip(f"BLOCKED D: {qb or ''} {'' if ready else why}".strip())
    from tollms.services.kb import ingestion as I
    from tollms.services.ocr.client import OcrClient
    from tollms.api.kb import service as kb_service
    from tollms.services.kb.qdrant_store import HttpQdrantStore
    tag = uuid.uuid4().hex[:8]
    me = user_factory(email=f"wfd-{tag}@tollma.ai")
    # scanned shape: valid %PDF with one blank page (no text) -> ocr path.
    # Deterministic fail-closed contract (no live OCR dependency): the ocr
    # service answers HTTP 200 with a failed item (e.g. MODEL_NOT_CAPABLE
    # when its model is unconfirmed) — ingestion must surface failed, never
    # fabricate text or index vectors.
    import httpx as _httpx

    def _dead_ocr(request: _httpx.Request) -> _httpx.Response:
        body = {"results": [{"doc_id": "scan", "status": "failed",
                             "result": None,
                             "error": "model 'qwen-vl-ocr' is not confirmed "
                                      "for OCR extraction",
                             "error_code": "MODEL_NOT_CAPABLE"}]}
        return _httpx.Response(200, json=body)

    from pypdf import PdfWriter
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.write(buf)
    scanned = buf.getvalue()
    res = asyncio.run(I.ingest_document(
        filename="scan.pdf", content_type="application/pdf", data=scanned,
        extraction_service=OcrClient(
            transport=_httpx.MockTransport(_dead_ocr))))
    assert res.status == "failed", res
    assert res.method == "ocr" and res.error_code == "MODEL_NOT_CAPABLE", \
        f"{res.error_code}: {res.error}"
    print(f"\nD OCR-step fail-closed ({res.error_code}), "
          f"no vectors indexed)")
    # native doc -> full live RAG on the platform nomic space
    emb = _platform_model(client, db, me["id"], BGE_KEY, BGE_DIMS)
    r = client.post("/api/v1/kb", json={"name": f"wf-d-kb-{tag}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    filler = ("The quick brown fox jumps over the lazy dog near the riverbank. " * 12)
    native = _minipdf(["Project ToLLma toll bridge alpha extracts document text. " * 8 + filler])
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("native.pdf", native, "application/pdf")})
    assert r.status_code == 202, r.text
    ing = asyncio.run(I.ingest_document(
        filename="native.pdf", content_type="application/pdf", data=native))
    assert ing.status == "ready" and ing.method == "native-text", ing.error
    assert "toll bridge alpha" in ing.text.lower()
    texts = [ing.text[i:i + 400] for i in range(0, min(len(ing.text), 1200), 400)]
    vecs = [_embd_embed_one(BGE_DEPLOY, t) for t in texts]
    store = HttpQdrantStore(base_url=QDRANT)
    tenant = {"user_id": me["id"], "org_id": ""}
    chunks, doc, coll = _chunk_and_index(
        db, store, kb["id"], tenant, BGE_KEY, uuid.UUID(emb["id"]), texts, vecs)
    async def _q(q: str) -> list[float]:
        return await _embd_aembed(BGE_DEPLOY, q, kind="query")
    out = kb_service.retrieve_test(
        db, uuid.UUID(kb["id"]), uuid.UUID(me["id"]),
        query="toll bridge alpha", store=store, embed_query=_q)
    assert out["citations"] and "toll bridge" in json.dumps(out["citations"]).lower()
    print(f"VERIFIED D native RAG live: ingest={ing.method} chars={len(ing.text)} "
          f"citations={len(out['citations'])} (OCR step BLOCKED, rest live)")
    httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{coll}")


# --- E: agent + prompt + KB attach + tool + REAL gpt-oss:20b -> approval -> resume
def test_wf_e_agent_live_llm_tool_approval(client, db, user_factory) -> None:
    ow = _ow_ok()
    if ow:
        pytest.skip(f"BLOCKED E: {ow}")
    import uuid as _u
    from tollms.api.providers import service as providers_service
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.agents import executor
    from tollms.services.gateway.adapters.base import ChatMessage
    from tollms.services.gateway.factory import build_adapter
    from tollms.services.tools import registry as registry_engine
    from tollms.services.tools.registry import TransportResponse
    tag = uuid.uuid4().hex[:8]
    pid, chat_mid, _ = _ow_provider_model(client, user_factory, f"e{tag}")
    me = client.get("/auth/me").json()
    uid = _u.UUID(me["id"])
    # prompt library: template + version + publish (instructions source)
    r = client.post("/api/v1/prompts", json={"name": f"wf-e-prompt-{tag}"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = client.post(f"/api/v1/prompts/{tid}/versions", json={
        "user_template": "Call the echo tool with q=ping, then answer briefly.",
        "system_text": "You are a concise agent. Use the echo tool when asked."})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    # KB attach: tiny local space (binding only, no live vectors needed here)
    _promote_admin(db, me["id"])
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": f"wfe{tag}", "provider": "local",
                          "dimensions": 8, "status": "active"})
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/kb", json={"name": f"wf-e-kb-{tag}",
                                        "embedding_model_id": r.json()["id"]})
    assert r.status_code == 201, r.text
    kb_id = r.json()["id"]
    # REAL registry tool path (echo transport: no network, no secrets)
    r = client.post("/api/v1/tools", json={
        "name": "wfe-echo", "kind": "http", "approval_required": True,
        "risk": "high", "schema": {"type": "object",
                                   "properties": {"q": {"type": "string"}},
                                   "required": ["q"]}})
    assert r.status_code == 201, r.text
    tool_id = r.json()["id"]
    seen: dict = {}
    def echo_transport(request, timeout=None):
        args = getattr(request, "payload", {}) or {}
        seen.update(args if isinstance(args, dict) else {})
        return TransportResponse(status=200, body={"echo": args})
    async def real_tool(call_tool_id, args):
        res = registry_engine.invoke(
            db, _u.UUID(tool_id), args if isinstance(args, dict) else {},
            invoked_by=uid, transport=echo_transport,
            endpoint="http://93.184.216.0/echo", pre_approved=True)
        assert res.status == "succeeded", res
        return {"output": f"echo:{res.output}", "cost": "0.000001"}
    # agent + version binding tool + KB, model points at the REAL chat model
    r = client.post("/api/v1/agents", json={"name": f"wf-e-agent-{tag}"})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    r = client.post(f"/api/v1/agents/{aid}/versions", json={
        "instructions": "Call the echo tool with q=ping, then answer briefly.",
        "model_config": {"mode": "explicit", "model_id": chat_mid},
        "execution_limits": {"max_iterations": 5, "max_tool_calls": 5,
                             "max_cost_usd": 1.0, "max_duration_s": 300},
        "bindings": {"tool_ids": [tool_id], "kb_ids": [kb_id]}})
    assert r.status_code == 201, r.text
    ver = r.json()
    assert set(ver["kb_ids"]) == {kb_id} and tool_id in ver["tool_ids"]
    r = client.post(f"/api/v1/agents/{aid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    provider = db.get(Provider, _u.UUID(pid))
    model = db.get(AIModel, _u.UUID(chat_mid))
    creds = providers_service.decrypted_credentials(provider)
    adapter = build_adapter(provider, model, creds)
    FULL_DEFS = [{"type": "function", "function": {
        "name": "wfe-echo", "description": "echo back q",
        "parameters": {"type": "object",
                       "properties": {"q": {"type": "string"}},
                       "required": ["q"]}}}]
    async def live_parking_model(messages, tools=None):
        cms = [ChatMessage(role=m.get("role", "user"),
                           content=m.get("content", "")) for m in messages]
        res = await adapter.chat(cms, tools=FULL_DEFS, tool_choice="any")
        calls = [{"id": c.get("id", ""), "name": c.get("name", ""),
                  "arguments": c.get("arguments", "")} for c in res.tool_calls]
        return {"text": res.text or "",
                "tool_calls": calls,
                "tokens": {"in": res.prompt_tokens or 5,
                           "out": res.completion_tokens or 5},
                "cost": "0.000001"}
    async def live_finishing_model(messages, tools=None):
        cms = [ChatMessage(role=m.get("role", "user"),
                           content=m.get("content", "")) for m in messages]
        cms.append(ChatMessage(role="user", content="Tool approved. Reply with exactly: DONE"))
        res = await adapter.chat(cms)
        return {"text": res.text or "",
                "tool_calls": [],
                "tokens": {"in": res.prompt_tokens or 5,
                           "out": res.completion_tokens or 5},
                "cost": "0.000001"}
    run, replayed = executor.create_run(
        db, agent_id=_u.UUID(aid), agent_version_id=_u.UUID(ver["id"]),
        owner_user_id=uid, owner_org_id=None, initiated_by_user_id=uid,
        trace_id=f"tr-wfe-{tag}", idempotency_key=f"wfe-{tag}")
    assert replayed is False
    parked = executor.run_loop(db, run["id"], "please echo ping",
                               model_call=live_parking_model,
                               tool_call=real_tool)
    assert parked["status"] == "awaiting_approval", parked
    pend = executor.list_pending_approvals(db, run["id"])
    assert len(pend) == 1
    print(f"\nE live park: REAL {CHAT_MODEL} emitted tool call, "
          f"awaiting_approval approvals=1")
    apid = str(pend[0]["id"])
    r = client.post(f"/api/v1/agent-runs/approvals/{apid}/approve",
                    json={"comment": "wfe reviewer ok"})
    assert r.status_code == 200, r.text
    r = client.get(f"/api/v1/agent-runs/approvals/{apid}")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["decision_note"] == "wfe reviewer ok"
    # status-quo policy: re-issue re-parks (verify, do not fix here)
    again = executor.run_loop(db, run["id"], "please echo ping",
                              model_call=live_parking_model,
                              tool_call=real_tool)
    assert again["status"] == "awaiting_approval", again
    pend2 = executor.list_pending_approvals(db, run["id"])
    assert len(pend2) == 1
    r = client.post(f"/api/v1/agent-runs/approvals/{str(pend2[0]['id'])}/approve",
                    json={"comment": "second ok"})
    assert r.status_code == 200, r.text
    done = executor.run_loop(db, run["id"], "please echo ping",
                             model_call=live_finishing_model,
                             tool_call=real_tool)
    assert done["status"] == "succeeded", done
    steps = executor.list_steps(db, run["id"])
    assert any(s["kind"] == "tool" for s in steps)
    assert any(s["kind"] == "llm" for s in steps)
    assert (done["total_tokens"] or 0) > 0
    # stranger oracle on the agent
    user_factory(email=f"e-stranger-{tag}@tollma.ai")
    assert client.get(f"/api/v1/agents/{aid}").status_code == 404
    print(f"VERIFIED E live: REAL {CHAT_MODEL} tool->approval->re-park->"
          f"succeeded steps={len(steps)} tokens={done['total_tokens']}")


# --- F: memory -> recall -> perms; live eval scorer; traces; authZ negatives
def test_wf_f_memory_eval_traces_live(client, db, user_factory) -> None:
    ow = _ow_ok()
    if ow:
        pytest.skip(f"BLOCKED F: {ow}")
    import uuid as _u
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.api.providers import service as providers_service
    from tollms.services.gateway.factory import build_adapter
    from tollms.services.gateway.adapters.base import ChatMessage
    from tollms.api.evals import service as eval_service
    from tollms.api.evals.schemas import RunCreate
    from tollms.services.evals.runner import CaseOutcome
    tag = uuid.uuid4().hex[:8]
    pid, chat_mid, _ = _ow_provider_model(client, user_factory, f"f{tag}")
    me = client.get("/auth/me").json()
    # platform-default row: the memory initial-embed queue resolves it
    # via the registry. embd serves the deployment id case-sensitively --
    # the sanitized registry key 404s on the wire (MODEL_NOT_FOUND), so the
    # live dims probe uses the deployment ref (BGE_DEPLOY), exactly like the
    # KB workflows (C/D) do. Registry key stays for rows/collections only.
    from tollms.core.config import get_settings
    _platform_model(client, db, me["id"],
                    get_settings().embedding_platform_default,
                    _live_dims(BGE_DEPLOY))
    # user-scoped memory
    r = client.post("/api/v1/memory", json={
        "scope_type": "user", "scope_id": me["id"],
        "content": "wf-f user prefers concise answers", "consent": True})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = client.post("/api/v1/memory/recall-preview", json={
        "scope_type": "user", "scope_id": me["id"],
        "query": "concise answers", "consent": True})
    assert r.status_code == 200, r.text
    assert any(h["fact_id"] == fid for h in r.json()["hits"])
    # org-scoped memory (member recalls, stranger 404s)
    r = client.post("/api/v1/orgs", json={"name": f"wf-f-org-{tag}"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = client.post("/api/v1/memory", json={
        "scope_type": "org", "scope_id": oid,
        "content": "wf-f org policy is zero retention", "consent": True})
    assert r.status_code == 201, r.text
    ofid = r.json()["id"]
    r = client.post("/api/v1/memory/recall-preview", json={
        "scope_type": "org", "scope_id": oid,
        "query": "zero retention", "consent": True})
    assert r.status_code == 200, r.text
    assert any(h["fact_id"] == ofid for h in r.json()["hits"])
    # sensitive without consent stays hidden (perms), with consent surfaces
    r = client.post("/api/v1/memory", json={
        "scope_type": "user", "scope_id": me["id"],
        "content": "wf-f medical note", "sensitive": True, "consent": True})
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/memory/recall-preview", json={
        "scope_type": "user", "scope_id": me["id"], "query": "medical"})
    assert r.status_code == 200 and r.json()["hits"] == []
    r = client.post("/api/v1/memory/recall-preview", json={
        "scope_type": "user", "scope_id": me["id"], "query": "medical",
        "include_sensitive": True, "consent": True})
    assert r.status_code == 200 and len(r.json()["hits"]) == 1
    from tollms.models.embedding_mappings import MemoryFactEmbedding
    nmap = db.scalar(select(func.count(MemoryFactEmbedding.id)))
    assert (nmap or 0) >= 3, f"initial-embed queue rows missing: {nmap}"
    # eval dataset (user-owned) + live scorer: at least one REAL model case
    r = client.post("/api/v1/evals/datasets", json={"name": f"wf-f-ds-{tag}"})
    assert r.status_code == 201, r.text
    ds = r.json()["id"]
    r = client.post(f"/api/v1/evals/datasets/{ds}/items", json={"items": [
        {"input_ref": "Reply with exactly: BLUE",
         "expected": {"match": "contains", "value": "BLUE"}},
        {"input_ref": "Reply with exactly: BLUE",
         "expected": {"match": "exact", "value": "zzz-no-match"}}]})
    assert r.status_code in (200, 201), r.text
    provider = db.get(Provider, _u.UUID(pid))
    model = db.get(AIModel, _u.UUID(chat_mid))
    creds = providers_service.decrypted_credentials(provider)
    adapter = build_adapter(provider, model, creds)
    async def live_scorer(target_type: str, target_id: str, case: dict):
        res = await adapter.chat(
            [ChatMessage(role="user", content=case["input_ref"][:200])])
        return CaseOutcome(actual=res.text or "", latency_ms=5.0)
    def scorer(tt, tid, case):
        return asyncio.run(live_scorer(tt, tid, case))
    run = eval_service.start_run(
        db, _u.UUID(me["id"]), _u.UUID(ds), RunCreate(
            target_type="model_behavior", target_id="live-gptoss"),
        execute_case=scorer)
    assert run["status"] in ("succeeded", "partial", "failed"), run
    agg = run.get("aggregate") or {}
    assert agg.get("n") == 2, agg
    assert agg.get("pass_rate", 0) >= 0.5, agg  # live BLUE contains-match passes
    print(f"\nF live eval: REAL {CHAT_MODEL} scorer status={run['status']} "
          f"aggregate={json.dumps(agg)[:160]}")
    # org-owned eval dataset reads back for the member
    r = client.post("/api/v1/evals/datasets",
                    json={"name": f"wf-f-orgds-{tag}", "owner_org_id": oid})
    assert r.status_code == 201, r.text
    org_ds = r.json()["id"]
    assert org_ds
    # traces: real PG rows (Trace/Span ORM) + live API reads
    from tollms.models.tracing import Span, Trace
    tr_user = f"tr-wff-u-{tag}"
    tr_org = f"tr-wff-o-{tag}"
    db.add(Trace(trace_id=tr_user, scope_type="user", scope_id=_u.UUID(me["id"]),
                 root_kind="chat", status="succeeded"))
    db.add(Trace(trace_id=tr_org, scope_type="org", scope_id=_u.UUID(oid),
                 root_kind="agent_run", status="succeeded"))
    db.flush()
    db.add(Span(span_id=f"sp-u-{tag}", trace_id=tr_user, kind="model",
                latency_ms=12))
    db.add(Span(span_id=f"sp-o-{tag}", trace_id=tr_org, kind="tool",
                latency_ms=3))
    db.commit()
    r = client.get("/api/v1/traces",
                   params={"scope_type": "user", "scope_id": me["id"]})
    assert r.status_code == 200, r.text
    assert any(t["trace_id"] == tr_user for t in r.json()["items"])
    r = client.get(f"/api/v1/traces/{tr_user}",
                   params={"scope_type": "user", "scope_id": me["id"]})
    assert r.status_code == 200 and r.json()["span_count"] == 1, r.text
    r = client.get("/api/v1/traces",
                   params={"scope_type": "org", "scope_id": oid})
    assert r.status_code == 200, r.text
    assert any(t["trace_id"] == tr_org for t in r.json()["items"])
    # authZ negatives as a stranger (non-member): every surface 404s
    user_factory(email=f"f-stranger-{tag}@tollma.ai")
    assert client.get(f"/api/v1/memory/{fid}").status_code == 404
    assert client.get(f"/api/v1/memory/{ofid}").status_code == 404
    assert client.get(f"/api/v1/evals/datasets/{ds}").status_code == 404
    r = client.get("/api/v1/traces/tr-wff-u-none",
                   params={"scope_type": "user", "scope_id": me["id"]})
    assert r.status_code == 404
    r = client.get(f"/api/v1/traces/{tr_user}",
                   params={"scope_type": "user", "scope_id": me["id"]})
    assert r.status_code == 404, r.text  # stranger reading my user scope
    print(f"VERIFIED F live: user+org memory recall+perms, eval "
          f"({CHAT_MODEL} scorer), user+org traces, stranger 404s")


# --- P0.6a: two dims (768 live nomic + 384 bge/fastembed-or-synthetic) via Qdrant
def test_wf_p06_twospace_isolation(client, db, user_factory) -> None:
    qb = _qdrant_ok()
    if qb:
        pytest.skip(f"BLOCKED P0.6a: {qb}")
    from tollms.services.kb.qdrant_store import HttpQdrantStore, check_space
    tag = uuid.uuid4().hex[:8]
    store = HttpQdrantStore(base_url=QDRANT)
    k768, k384 = f"wfp768{tag}", f"wfp384{tag}"
    m768 = SimpleNamespace(model_key=k768, dimensions=768, metric="cosine")
    m384 = SimpleNamespace(model_key=k384, dimensions=384, metric="cosine")
    c768, c384 = store.ensure_collection(m768), store.ensure_collection(m384)
    try:
        cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{c768}").json()
        assert cfg["result"]["config"]["params"]["vectors"]["size"] == 768
        cfg = httpx.Client(timeout=10.0).get(f"{QDRANT}/collections/{c384}").json()
        assert cfg["result"]["config"]["params"]["vectors"]["size"] == 384
        v768, plumbing768 = None, True
        if _embd_ready()[0]:
            try:
                v768 = _embd_embed_one(NOMIC, "toll bridge alpha")
                plumbing768 = False
            except Exception:
                v768 = None
        if v768 is None and OW_BASE and OW_KEY:
            try:  # raw single-text OpenWebUI call (no DB rows needed)
                rr = httpx.Client(timeout=60.0).post(
                    f"{OW_BASE}/v1/embeddings",
                    json={"model": NOMIC, "input": ["toll bridge alpha"]},
                    headers={"Authorization": f"Bearer {OW_KEY}"})
                cand = (rr.json().get("data") or [{}])[0].get("embedding") or []
                if rr.status_code == 200 and len(cand) == 768:
                    v768, plumbing768 = [float(x) for x in cand], False
            except Exception:
                v768 = None
        if v768 is None:
            v768 = [0.01] * 768  # PLUMBING-ONLY fallback
        v384, plumbing384 = None, True
        injected = os.environ.get("WF_P06_VEC384", "")
        if injected:
            try:
                cand = json.loads(injected)
                if isinstance(cand, list) and len(cand) == 384:
                    v384, plumbing384 = [float(x) for x in cand], False
            except Exception:
                v384 = None
        if v384 is None and os.path.exists(LIVE_PY) and os.path.isdir(CACHE_DIR):
            try:
                payload = json.dumps({"texts": ["toll bridge alpha"], "model": BGE_SMALL})
                code = ("import json,sys; from fastembed import TextEmbedding; "
                        "p=json.load(sys.stdin); e=TextEmbedding(p['model']); "
                        "print(json.dumps([list(map(float,v)) for v in e.embed(p['texts'])]))")
                env = dict(os.environ, FASTEMBED_CACHE_DIR=CACHE_DIR)
                proc = subprocess.run([LIVE_PY, "-c", code], input=payload,
                                      capture_output=True, text=True,
                                      env=env, timeout=600)
                if proc.returncode == 0:
                    v384 = json.loads(proc.stdout)[0]
                    plumbing384 = False
            except Exception:
                v384 = None
        if v384 is None:
            h = hashlib.sha256(b"toll bridge alpha").digest()
            v384 = [((h[i % len(h)] / 255.0) - 0.5) for i in range(384)]
        src384 = ("injected host fastembed bge-small-en-v1.5" if injected and not plumbing384
                  else ("local fastembed bge-small-en-v1.5" if not plumbing384 else "synthetic"))
        assert len(v768) == 768 and len(v384) == 384
        async def _io():
            await store.upsert(c768, [{"id": str(uuid.uuid4()), "vector": v768,
                                       "payload": {"org_id": "", "user_id": "u",
                                                   "kb_id": "k", "doc_id": "d",
                                                   "chunk_id": "c768",
                                                   "embedding_model_id": k768}}])
            await store.upsert(c384, [{"id": str(uuid.uuid4()), "vector": v384,
                                       "payload": {"org_id": "", "user_id": "u",
                                                   "kb_id": "k", "doc_id": "d",
                                                   "chunk_id": "c384",
                                                   "embedding_model_id": k384}}])
            return await store.search(
                c384, v768, model=m384, tenant={"user_id": "u", "org_id": ""},
                allowed_ids={"c384"}, top_k=5)
        with pytest.raises(Exception):
            check_space(c384, m384, v768)  # 768-vector into 384 space refuses
        with pytest.raises(Exception):
            asyncio.run(_io())
        verdict384 = (f"VERIFIED live fastembed 384 ({src384})" if not plumbing384
                        else "PLUMBING-ONLY (synthetic 384)")
        verdict768 = "PLUMBING-ONLY (synthetic 768)" if plumbing768 else "VERIFIED live nomic 768"
        print(f"\nP0.6a two-space isolation: {c768}(768,{verdict768}) + "
              f"{c384}(384,{verdict384}) coexist; cross-space refused")
    finally:
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{c768}")
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{c384}")


# --- P0.6b: purge read-back (live Qdrant ops; synthetic 8d vectors PLUMBING-ONLY)
def test_wf_p06_purge_readback(client, db, user_factory) -> None:
    qb = _qdrant_ok()
    if qb:
        pytest.skip(f"BLOCKED P0.6b: {qb}")
    import uuid as _u
    from sqlalchemy import select as _select
    from tollms.api.kb import purge as purge_api
    from tollms.api.kb import service as kb_service
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.services.kb.qdrant_store import HttpQdrantStore
    tag = uuid.uuid4().hex[:8]
    me = user_factory(email=f"wfp-{tag}@tollma.ai")
    emb = _platform_model(client, db, me["id"], f"wfpurg{tag}", 8)
    r = client.post("/api/v1/kb", json={"name": f"wf-purge-kb-{tag}",
                                        "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb_id = r.json()["id"]
    r = client.post(f"/api/v1/kb/{kb_id}/documents",
                    files={"file": ("purge.txt", b"purge me body text", "text/plain")})
    assert r.status_code == 202, r.text
    doc_id = _u.UUID(r.json()["document_id"])
    from tollms.models.kb import KbDocument as _KbDocument
    doc = db.get(_KbDocument, doc_id)
    doc.status = "ready"
    chunk = KbChunk(doc_id=doc.id, chunk_no=0, chars="purge me body text",
                    token_count=4)
    db.add(chunk)
    db.flush()
    model = SimpleNamespace(model_key=f"wfpurg{tag}", dimensions=8, metric="cosine")
    store = HttpQdrantStore(base_url=QDRANT)
    coll = store.ensure_collection(model)
    try:
        row = MH.queue_mapping(db, KbChunkEmbedding, ref_id=chunk.id,
                               model_id=_u.UUID(emb["id"]),
                               collection_name=coll)
        db.commit()
        MH.mark_indexed(db, row)
        db.commit()
        n = asyncio.run(store.upsert(coll, [{
            "id": str(row.point_id), "vector": [0.1] * 8,
            "payload": {"org_id": "", "user_id": me["id"], "kb_id": kb_id,
                        "doc_id": str(doc.id), "chunk_id": str(chunk.id),
                        "embedding_model_id": model.model_key}}]))
        assert n == 1
        pid = str(row.point_id)
        assert asyncio.run(store.point_exists(coll, pid)) is True
        purge_api.register_qdrant_purger(purge_api._real_qdrant_purger)
        try:
            kb_service.delete_document(db, _u.UUID(kb_id), doc_id, _u.UUID(me["id"]),
                                       store=store)
        finally:
            purge_api.reset_seams()
        assert asyncio.run(store.point_exists(coll, pid)) is False  # read-back
        assert db.scalar(_select(func.count(KbChunk.id)).where(
            KbChunk.doc_id == doc_id)) == 0
        assert db.get(type(doc), doc_id).status == "purged"
        print("\nVERIFIED P0.6b purge read-back live: qdrant point gone, "
              "chunks hard-deleted, doc kept as purged audit row "
              "(vectors synthetic 8d PLUMBING-ONLY)")
    finally:
        httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{coll}")
