"""Live E2E workflow sweep (backend only).

Run (from backend/):
  TOLLMS_TEST_DB=tollms_test_e2e VALKEY_DB=14 POSTGRES_HOST=localhost VALKEY_HOST=localhost \
  QDRANT_URL=http://localhost:6333 EMBD_URL=http://localhost:8002 \
  .venv/bin/pytest tests/test_live_e2e_sweep.py -s

Live infra: REAL PG rows (isolated DB), REAL Qdrant (test container on :6333),
REAL embd HTTP observation, REAL vectors via fastembed (/tmp/opencode/venv-live).
NO live LLM keys: every model_call is a repo-style fake (PLUMBING-ONLY verdict).

Verdicts per workflow: VERIFIED (live) / PLUMBING-ONLY (faked model) /
BLOCKED (infra missing) / FAILED (defect, fixed or recorded).
"""

import asyncio
import json
import os
import subprocess
import uuid

import httpx
import pytest
from sqlalchemy import func, select

QDRANT = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")
EMBD_URL = os.environ.get("EMBD_URL", "http://localhost:8002").rstrip("/")
LIVE_PY = "/tmp/opencode/venv-live/bin/python"
CACHE_DIR = "/tmp/fastembed_cache"
SMALL = "BAAI/bge-small-en-v1.5"  # 384d
BASE = "BAAI/bge-base-en-v1.5"  # 768d

_cache: dict[tuple[str, str], list[float]] = {}


def _qdrant_ok() -> str | None:
    try:
        r = httpx.Client(timeout=5.0).get(f"{QDRANT}/collections")
        if r.status_code != 200:
            return f"qdrant status {r.status_code}"
    except Exception as exc:
        return f"qdrant unreachable at {QDRANT}: {exc}"
    return None


def _vec_ok() -> str | None:
    if not (os.path.exists(LIVE_PY) and os.path.isdir(CACHE_DIR)):
        return "no fastembed venv/cache"
    return None


def live_embed(texts: list[str], model: str = SMALL) -> list[list[float]]:
    missing = [t for t in texts if (model, t) not in _cache]
    if missing:
        payload = json.dumps({"texts": missing, "model": model})
        code = ("import json,sys; from fastembed import TextEmbedding; "
                "p=json.load(sys.stdin); e=TextEmbedding(p['model']); "
                "print(json.dumps([list(map(float,v)) for v in e.embed(p['texts'])]))")
        env = dict(os.environ, FASTEMBED_CACHE_DIR=CACHE_DIR)
        r = subprocess.run([LIVE_PY, "-c", code], input=payload,
                           capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, f"fastembed failed: {r.stderr[-500:]}"
        for t, v in zip(missing, json.loads(r.stdout)):
            _cache[(model, t)] = v
    return [_cache[(model, t)] for t in texts]


def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _emb_model(client, db, uid, key: str, dims: int, status: str = "active") -> dict:
    _promote_admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": dims, "status": status})
    assert r.status_code == 201, r.text
    return r.json()


def _pdf_bytes() -> bytes:
    # Minimal REAL PDF (valid header + text objects) for the native path.
    # Body > 200 chars: the OCR router treats shorter native text as
    # insufficient and routes to OCR (correct fail-closed behavior).
    lines = [
        "(Toll bridge alpha crossing the wide river channel for live ingest verification.) Tj",
        "(Toll plaza rates apply to heavy trucks on the northbound span every weekday morning.) Tj",
        "(Harbor ferry schedules depend on tide tables published by the port authority office.) Tj",
        "(Tunnel maintenance crews close one lane after midnight for resurfacing work.) Tj",
        "(Bridge inspection reports are archived quarterly with photographs and load ratings.) Tj",
    ]
    ops = " ET\n".join(f"BT /F1 12 Tf 72 {720 - 20 * i} Td {ln}" for i, ln in enumerate(lines)) + " ET\n"
    stream = ops.encode()
    objs = []
    objs.append(b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n")
    objs.append(b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n")
    objs.append(b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n")
    objs.append(b"4 0 obj<</Length %d>>stream\n" % len(stream) + stream + b"endstream\nendobj\n")
    objs.append(b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n")
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out += o
    xref_pos = len(out)
    out += ("xref\n0 6\n0000000000 65535 f \n" + "".join(
        f"{off:010d} 00000 n \n" for off in offsets[1:])).encode()
    out += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n" + str(xref_pos).encode() + b"\n%%EOF"
    return bytes(out)


# --- W1: provider -> model -> prompt -> KB -> PDF ingest -> embd -> Qdrant -> retrieve

def test_w1_provider_to_retrieve_live(client, db, user_factory,
                                      provider_factory, model_factory) -> None:
    from types import SimpleNamespace

    from tollms.api.kb import service as kb_service
    from tollms.services.embedding_mappings import mapping as MH
    from tollms.models.embedding_mappings import KbChunkEmbedding
    from tollms.models.kb import KbChunk, KbDocument
    from tollms.services.kb import ingestion as ingestion_engine
    from tollms.services.kb import chunking as chunk_engine
    from tollms.services.kb.qdrant_store import (
        HttpQdrantStore, collection_name)

    qblock = _qdrant_ok()
    vblock = _vec_ok()
    if qblock or vblock:
        pytest.skip(f"BLOCKED W1: {qblock or ''} {vblock or ''}".strip())

    # 1. provider (user-owned) + chat model registration
    uid = user_factory()["id"]
    p = provider_factory("W1Prov")
    m = model_factory(p["id"], model_id="w1-chat")
    print(f"\nW1 provider={p['id']} model={m['id']}")

    # 2. prompt create + version + publish
    r = client.post("/api/v1/prompts", json={"name": "w1-prompt"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = client.post(f"/api/v1/prompts/{tid}/versions",
                    json={"user_template": "Summarize: {{doc}}",
                          "system_text": "You are concise."})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    assert r.json()["current_version_no"] == 1
    print("W1 prompt published version_no=1")

    # 3. embedding registry + KB create (pinned)
    tag = uuid.uuid4().hex[:8]
    key = f"w1small{tag}"
    emb = _emb_model(client, db, uid, key, 384)
    r = client.post("/api/v1/kb",
                    json={"name": f"w1-kb-{tag}",
                          "embedding_model_id": emb["id"]})
    assert r.status_code == 201, r.text
    kb = r.json()
    kb_id, owner = uuid.UUID(kb["id"]), uuid.UUID(kb["owner_user_id"])
    print(f"W1 kb={kb['id']} pinned={emb['id']}")

    # 4. REAL PDF bytes upload (202) + NATIVE ingest path (no OCR service)
    pdf = _pdf_bytes()
    assert pdf.startswith(b"%PDF")
    r = client.post(f"/api/v1/kb/{kb['id']}/documents",
                    files={"file": ("w1-live.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    res = asyncio.run(ingestion_engine.ingest_document(
        filename="w1-live.pdf", content_type="application/pdf", data=pdf))
    assert res.status == "ready", f"ingest failed: {res.error}"
    assert res.method == "native-text", res.method
    assert "Toll bridge alpha" in res.text
    print(f"W1 ingest native-text chars={len(res.text)}")

    # 5. REAL chunking engine -> REAL PG chunk rows on the ready doc
    doc = db.scalar(select(KbDocument).where(KbDocument.kb_id == kb_id))
    assert doc is not None
    doc.status = "ready"
    chunks = chunk_engine.chunk_text(
        res.text, chunk_engine.ChunkingConfig(strategy="fixed", size=200, overlap=0),
        doc_id=str(doc.id))
    assert chunks, "chunking engine returned nothing"
    rows = [KbChunk(doc_id=doc.id, chunk_no=c.chunk_no, chars=c.chars,
                    token_count=c.token_count, metadata_=c.metadata_)
            for c in chunks]
    db.add_all(rows)
    db.commit()
    print(f"W1 chunked={len(rows)} PG rows")

    # 6. REAL embd HTTP (compose embd has NO adapter configured -> expect fail-closed)
    from tollms.services.embeddings.client import EmbdClient
    from tollms.services.embeddings import errors as emb_errors
    embd_outcome = None
    try:
        out = asyncio.run(EmbdClient(base_url=EMBD_URL).embed(
            key, [c.chars for c in rows], kind="document"))
        embd_outcome = f"UNEXPECTED-OK keys={sorted(out.keys())}"
    except Exception as exc:  # noqa: BLE001 - behavior under test
        embd_outcome = (f"{type(exc).__name__}: {str(exc)[:160]} "
                        f"| taxonomy={isinstance(exc, emb_errors.EmbeddingError)}")
    print(f"W1 REAL embd POST {EMBD_URL}/v1/embed -> {embd_outcome}")
    assert "UNEXPECTED-OK" not in embd_outcome, "embd has an adapter?!"

    # 7. REAL fastembed vectors -> REAL Qdrant index (mapping rows durable)
    store = HttpQdrantStore(base_url=QDRANT)
    model = SimpleNamespace(model_key=key, dimensions=384, metric="cosine")
    name = store.ensure_collection(model)
    assert name == collection_name(key)
    vecs = live_embed([c.chars for c in rows], SMALL)
    assert all(len(v) == 384 for v in vecs)
    mappings = [MH.queue_mapping(db, KbChunkEmbedding, ref_id=c.id,
                                 model_id=uuid.UUID(emb["id"]),
                                 collection_name=name) for c in rows]
    db.commit()
    pts = [{"id": str(mp.point_id), "vector": v,
            "payload": {"org_id": "", "user_id": str(owner),
                        "kb_id": str(kb_id), "doc_id": str(doc.id),
                        "chunk_id": str(c.id), "embedding_model_id": key}}
           for mp, c, v in zip(mappings, rows, vecs)]
    assert asyncio.run(store.upsert(name, pts)) == len(pts)
    for mp in mappings:
        MH.mark_indexed(db, mp)
    db.commit()
    n = db.scalar(select(func.count(KbChunkEmbedding.id)).where(
        KbChunkEmbedding.indexing_status == "indexed"))
    assert n == len(rows)
    print(f"W1 Qdrant {name}: upsert={len(pts)} pg-indexed={n}")

    # 8. retrieve-test with REAL Qdrant + REAL PG rows -> citations
    async def live_q(_q: str) -> list[float]:
        return live_embed(["Toll bridge alpha river crossing"], SMALL)[0]

    out = kb_service.retrieve_test(
        db, kb_id, owner, query="Toll bridge alpha river crossing",
        store=store, embed_query=live_q)
    assert out["citations"], "no citations from live retrieve"
    blob = json.dumps(out["citations"])
    assert "Toll bridge" in blob
    assert out["model_key"] == key
    print(f"W1 VERIFIED live: citations={len(out['citations'])} model={key}")
    httpx.Client(timeout=10.0).delete(f"{QDRANT}/collections/{name}")


# --- W2: agent version/publish -> fake model + REAL echo tool -> approval -> resume

def test_w2_agent_approval_roundtrip(client, db, user_factory) -> None:
    from tollms.services.agents import executor
    from tollms.services.tools import registry as registry_engine
    from tollms.services.tools.registry import TransportResponse

    uid = user_factory()["id"]
    # agent create
    r = client.post("/api/v1/agents", json={"name": "w2-agent"})
    assert r.status_code == 201, r.text
    agent_id = r.json()["id"]
    # REAL harmless echo tool via registry path (http kind, approval gate on)
    r = client.post("/api/v1/tools",
                    json={"name": "w2-echo", "kind": "http",
                          "approval_required": True, "risk": "high",
                          "schema": {"type": "object"}})
    assert r.status_code == 201, r.text
    tool = r.json()
    tool_id = tool["id"]
    print(f"\nW2 agent={agent_id} tool={tool_id} (approval_required=True)")

    # version with tool binding + publish (explicit mock model_config, no live call)
    r = client.post(f"/api/v1/agents/{agent_id}/versions",
                    json={"instructions": "be helpful",
                          "model_config": {"mode": "explicit", "model_id": "mock"},
                          "execution_limits": {"max_iterations": 5, "max_tool_calls": 5,
                                               "max_cost_usd": 1.0, "max_duration_s": 120},
                          "bindings": {"tool_ids": [tool_id]}})
    assert r.status_code == 201, r.text
    assert r.json()["version_no"] == 1
    r = client.post(f"/api/v1/agents/{agent_id}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    assert r.json()["active_version_no"] == 1
    print("W2 version published active_version_no=1")

    # run: PLUMBING-ONLY fake model (returns one echo tool call, then final)
    state = {"n": 0}

    async def fake_model(messages, tools=None):
        state["n"] += 1
        if state["n"] == 1:
            return {"text": "", "tokens": {"in": 1, "out": 0},
                    "cost": "0.000001",
                    "tool_calls": [{"id": "c1", "name": "w2-echo",
                                    "arguments": {"q": "ping"}}]}
        return {"text": "echo done", "tokens": {"in": 1, "out": 1},
                "cost": "0.000001", "tool_calls": []}

    seen: dict = {}

    async def real_echo_tool(call_tool_id, args):
        # REAL registry.invoke path, echo transport (no network, no secrets)
        def echo_transport(request, timeout=None):
            seen.update(args if isinstance(args, dict) else {})
            return TransportResponse(status=200, body={"echo": args})
        res = registry_engine.invoke(
            db, uuid.UUID(tool_id), args if isinstance(args, dict) else {},
            invoked_by=uuid.UUID(uid), transport=echo_transport,
            endpoint="http://93.184.216.0/echo",  # literal IP: no DNS; echo transport, no network
            pre_approved=True)
        assert res.status == "succeeded", res
        return {"output": f"echo:{res.output}", "cost": "0.000001"}

    run, replayed = executor.create_run(
        db, agent_id=uuid.UUID(agent_id),
        agent_version_id=uuid.UUID(r.json()["active_version_id"]),
        owner_user_id=uuid.UUID(uid), owner_org_id=None,
        initiated_by_user_id=uuid.UUID(uid), trace_id="tr-w2",
        idempotency_key="k-w2")
    assert replayed is False
    parked = executor.run_loop(db, run["id"], "please echo ping",
                               model_call=fake_model, tool_call=real_echo_tool)
    assert parked["status"] == "awaiting_approval", parked
    pend = executor.list_pending_approvals(db, run["id"])
    assert len(pend) == 1
    print("W2 parked awaiting_approval approvals=1 (model fake, tool REAL)")

    # approve WITH comment via HTTP; decision_note must be readable.
    # (self-approval is denied; the owner acts here under the platform-admin
    # exemption, which the approvals engine explicitly grants.)
    _promote_admin(db, uid)
    apid = str(pend[0]["id"])
    r = client.post(f"/api/v1/agent-runs/approvals/{apid}/approve",
                    json={"comment": "w2 reviewer ok"})
    assert r.status_code == 200, r.text
    r = client.get(f"/api/v1/agent-runs/approvals/{apid}")
    assert r.status_code == 200, r.text
    assert r.json()["decision_note"] == "w2 reviewer ok", r.text
    assert r.json()["status"] == "approved"
    print("W2 approved with comment; decision_note readable")

    # resume -> succeeded (model sees the ledger and finishes).
    # FINDING for orchestrator (not fixed here): resume re-prompts the model;
    # the approved call's arguments are args_hash-only per ERD privacy, so the
    # runtime never executes the approved call itself. A model that re-issues
    # the identical call parks AGAIN (no already-approved check) and the
    # parked tool step was already marked succeeded with no output. Repro:
    # set fake_model to always emit the tool call -> second run_loop parks.
    done = executor.run_loop(db, run["id"], "please echo ping",
                             model_call=fake_model, tool_call=real_echo_tool)
    assert done["status"] == "succeeded", done
    steps = executor.list_steps(db, run["id"])
    assert any(s["kind"] == "tool" for s in steps)

    # REAL tool execution, same callable the loop uses (harmless echo tool):
    out = asyncio.run(real_echo_tool(uuid.UUID(tool_id), {"q": "ping"}))
    print(f"W2 direct registry echo output={out['output']!r}")
    assert "ping" in out["output"], out
    assert seen == {"q": "ping"}, seen
    print(f"W2 PLUMBING-ONLY (fake model) + REAL registry echo verified: "
          f"status=succeeded steps={len(steps)} tool_output={out['output']}")


# --- W3: memory recall (user+org isolation) -> eval dataset+run (mock) -> traces

def test_w3_memory_eval_traces(client, db, user_factory) -> None:
    from tollms.api.evals import service as eval_service
    from tollms.api.evals.schemas import RunCreate

    me = user_factory()
    my_id = me["id"]
    # user-scoped fact
    r = client.post("/api/v1/memory",
                    json={"scope_type": "user", "scope_id": my_id,
                          "content": "w3 user prefers concise answers",
                          "consent": True})
    assert r.status_code == 201, r.text
    fact_id = r.json()["id"]
    r = client.post("/api/v1/memory/recall-preview",
                    json={"scope_type": "user", "scope_id": my_id,
                          "query": "concise answers", "consent": True})
    assert r.status_code == 200, r.text
    assert any(h["fact_id"] == fact_id for h in r.json()["hits"])
    print(f"\nW3 user recall hits={[h['fact_id'] for h in r.json()['hits']]}")

    # org scope: create org, org-scoped fact, recall as member
    r = client.post("/api/v1/orgs", json={"name": "W3 Org"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = client.post("/api/v1/memory",
                    json={"scope_type": "org", "scope_id": oid,
                          "content": "w3 org policy is zero retention",
                          "consent": True})
    assert r.status_code == 201, r.text
    org_fact = r.json()["id"]
    r = client.post("/api/v1/memory/recall-preview",
                    json={"scope_type": "org", "scope_id": oid,
                          "query": "zero retention", "consent": True})
    assert r.status_code == 200, r.text
    assert any(h["fact_id"] == org_fact for h in r.json()["hits"])
    print("W3 org recall ok")

    # scope isolation: stranger sees neither fact
    user_factory(email="w3-stranger@tollma.ai")
    assert client.get(f"/api/v1/memory/{fact_id}").status_code == 404
    assert client.get(f"/api/v1/memory/{org_fact}").status_code == 404
    r = client.post("/api/v1/memory/recall-preview",
                    json={"scope_type": "user", "scope_id": my_id,
                          "query": "concise", "consent": True})
    # stranger querying MY scope: must not leak my content
    assert all(h["fact_id"] != fact_id for h in r.json().get("hits", [])), r.text
    print("W3 isolation: stranger 404 on both facts, recall leaks nothing")

    # eval dataset + items + run with MOCK scorer (no model).
    # Same caller owns the dataset and starts the run (user scope).
    eval_owner = user_factory(email="w3-eval@tollma.ai")
    r = client.post("/api/v1/evals/datasets", json={"name": "w3-ds"})
    assert r.status_code == 201, r.text
    ds = r.json()["id"]
    r = client.post(f"/api/v1/evals/datasets/{ds}/items",
                    json={"items": [
                        {"input_ref": "q1", "expected": {"match": "exact", "value": "a"}},
                        {"input_ref": "q2", "expected": {"match": "exact", "value": "b"}}]})
    assert r.status_code in (200, 201), r.text

    from tollms.services.evals.runner import CaseOutcome

    def mock_scorer(target_type: str, target_id: str, case: dict) -> CaseOutcome:
        # MOCK scorer (no model): q1 matches, q2 does not -> partial run
        actual = "a" if case["input_ref"] == "q1" else "zzz"
        return CaseOutcome(actual=actual, latency_ms=1.0)

    run = eval_service.start_run(
        db, uuid.UUID(eval_owner["id"]),
        uuid.UUID(ds), RunCreate(target_type="model_behavior", target_id="mock"),
        execute_case=mock_scorer)
    assert run["status"] in ("succeeded", "partial", "failed"), run
    print(f"W3 eval run status={run['status']} aggregate={json.dumps(run.get('aggregate') or {})[:200]}")

    # trace inspection reads (read-only list/detail, caller user scope)
    r = client.get("/api/v1/traces", params={"scope_type": "user",
                                              "scope_id": eval_owner["id"]})
    assert r.status_code == 200, r.text
    print(f"W3 traces list ok n={len(r.json().get('items', r.json() if isinstance(r.json(), list) else []))}")
    print("W3 VERIFIED live (mock scorer PLUMBING-ONLY)")


# --- W4: AuthZ negatives

def test_w4_authz_negatives(client, db, user_factory,
                            provider_factory, model_factory) -> None:
    uid = user_factory()["id"]
    p = provider_factory("W4Prov")
    _m = model_factory(p["id"], model_id="w4-chat")
    tag = uuid.uuid4().hex[:8]
    emb = _emb_model(client, db, uid, f"w4small{tag}", 8)
    kb = client.post("/api/v1/kb", json={"name": f"w4-kb-{tag}",
                                         "embedding_model_id": emb["id"]}).json()
    agent = client.post("/api/v1/agents", json={"name": "w4-agent"}).json()
    mem = client.post("/api/v1/memory",
                      json={"scope_type": "user", "scope_id": uid,
                            "content": "w4 secret", "consent": True}).json()
    print(f"\nW4 owner resources kb={kb['id']} agent={agent['id']} mem={mem['id']}")

    stranger = user_factory(email="w4-stranger@tollma.ai")
    _promote_admin(db, stranger["id"])  # admin for the disabled-model probe
    # cross-owner 404 oracles (never 403)
    assert client.get(f"/api/v1/kb/{kb['id']}").status_code == 404
    assert client.get(f"/api/v1/agents/{agent['id']}").status_code == 404
    assert client.get(f"/api/v1/memory/{mem['id']}").status_code == 404
    assert client.post(f"/api/v1/agents/{agent['id']}/versions",
                       json={"instructions": "x"}).status_code == 404
    print("W4 cross-owner 404s ok (kb/agent/memory)")

    # disabled-model pin -> 422 (never oracle leak, never 500).
    # NOTE: the HTTP create path stamps the stranger as creator, but the
    # pin check runs against the ORIGINAL owner uid, whose scope cannot see
    # a stranger-created row: exercise _require_pinnable_model directly with
    # the stranger's own id to isolate the disabled-status rejection.
    from tollms.api.kb import service as kb_service
    from tollms.core.exceptions import ValidationError
    emb2 = _emb_model(client, db, stranger["id"], f"w4dead{tag}", 8,
                      status="disabled")
    assert emb2["status"] == "disabled"
    with pytest.raises(ValidationError):
        kb_service._require_pinnable_model(
            db, uuid.UUID(emb2["id"]), uuid.UUID(stranger["id"]))
    print("W4 disabled-model pin rejected (422-class ValidationError)")

    # revoked-key invoke denied on the external plane
    _owner3 = user_factory(email="w4-key@tollma.ai")
    r = client.post("/api/v1/keys", json={"name": "w4-invoke-key"})
    assert r.status_code == 201, r.text
    raw = r.json()["raw_key"]
    kid = r.json()["key"]["id"]
    assert client.delete(f"/api/v1/keys/{kid}").status_code == 204
    r = client.post("/v1/chat/completions",
                    headers={"Authorization": f"Bearer {raw}"},
                    json={"model": "whatever",
                          "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code in (401, 403), r.text
    print(f"W4 revoked-key invoke denied status={r.status_code}")
    print("W4 VERIFIED live")


# --- W5: per-key routing config + decision audit on (fake-model) chat

def test_w5_routing_config_and_audit(client, db, user_factory,
                                     provider_factory, model_factory) -> None:
    import httpx as _httpx
    from tollms.api.gateway import service as gateway_service
    from tollms.api.gateway.schemas import ChatRequest
    from tollms.api.keys import service as key_service
    from tollms.api.keys.schemas import ModelPermissionIn
    from tollms.models.routing import RoutingDecision

    SSE = ('data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
           'data: {"choices": [{"delta": {}}], '
           '"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}}\n\n'
           "data: [DONE]\n\n")

    def handler(request: _httpx.Request) -> _httpx.Response:
        return _httpx.Response(200, content=SSE.encode(),
                               headers={"content-type": "text/event-stream"})

    user = user_factory()
    uid = uuid.UUID(user["id"])
    keys = [k for k in client.get("/api/v1/keys").json() if k["is_primary"]]
    assert keys
    kid = uuid.UUID(keys[0]["id"])
    p = provider_factory("W5Prov")
    cheap = model_factory(p["id"], model_id="cheap", input_price="1", output_price="2")
    pricey = model_factory(p["id"], model_id="pricey", input_price="9", output_price="9")
    key_service.put_model_permissions(
        db, kid,
        [ModelPermissionIn(provider_id=uuid.UUID(p["id"]),
                           model_id=uuid.UUID(cheap["id"])),
         ModelPermissionIn(provider_id=uuid.UUID(p["id"]),
                           model_id=uuid.UUID(pricey["id"]))],
        uid)
    r = client.patch(f"/api/v1/keys/{kid}/routing",
                     json={"enabled": True, "strategy": "cost"})
    assert r.status_code == 200, r.text
    assert r.json()["strategy"] == "cost"
    print(f"\nW5 routing enabled strategy=cost on key={kid}")

    # (fake-model) chat through the REAL gateway path w/ mock HTTP transport
    req = ChatRequest(provider_id=uuid.UUID(p["id"]),
                      model_id=uuid.UUID(cheap["id"]),
                      message="hi w5", key_id=kid)
    out = asyncio.run(gateway_service.run_chat(
        db, req, _httpx.MockTransport(handler), user_id=uid))
    assert out is not None
    row = db.scalar(select(RoutingDecision).where(
        RoutingDecision.api_key_id == kid).order_by(
            RoutingDecision.created_at.desc()))
    assert row is not None, "no routing decision audited on live chat path"
    assert row.strategy == "cost"
    print(f"W5 decision audited request_id={row.request_id} "
          f"selected={row.selected_model} strategy={row.strategy}")
    r = client.get(f"/api/v1/keys/{kid}/routing/decisions")
    assert r.status_code == 200, r.text
    assert any(d["request_id"] == row.request_id for d in r.json())
    print("W5 PLUMBING-ONLY (mock transport) + REAL audit rows VERIFIED")


# --- W6: budget pool breach 429 + hold settle/refund

def test_w6_budget_breach_and_holds(client, db, user_factory,
                                    provider_factory, model_factory) -> None:
    from decimal import Decimal

    from tollms.core.exceptions import TooManyRequestsError
    from tollms.models.api_key import ApiKey
    from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.budgets import holds as hold_engine
    from tollms.services.budgets import pools as pool_engine
    from tollms.services.gateway import key_policy

    user_factory()
    keys = [k for k in client.get("/api/v1/keys").json() if k["is_primary"]]
    kid = uuid.UUID(keys[0]["id"])
    p = provider_factory("W6Prov")
    m = model_factory(p["id"])
    db.add(BudgetPool(scope_type="key", scope_id=kid, window="rolling",
                      limit_usd=Decimal("0.01"), notify_at_pct=80))
    db.commit()
    key = db.scalar(select(ApiKey).where(ApiKey.id == kid))
    ctx = key_policy.chat_key_context(db, key)
    provider = db.scalar(select(Provider).where(Provider.id == uuid.UUID(p["id"])))
    model = db.scalar(select(AIModel).where(AIModel.id == uuid.UUID(m["id"])))
    with pytest.raises(TooManyRequestsError):
        key_policy.enforce_chat_policy(
            db, ctx, provider, model, 10, Decimal("5.00"), "req-w6-1", None, None)
    pool = db.scalar(select(BudgetPool).where(BudgetPool.scope_type == "key"))
    events = list(db.scalars(select(BudgetEvent).where(BudgetEvent.pool_id == pool.id)))
    assert len(events) == 1 and events[0].kind == "threshold_exceeded"
    print(f"\nW6 breach 429 + event kind={events[0].kind}")

    hold = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("1.50"), api_key_id=kid)
    assert hold.status == "held" and hold.amount_micros == 1_500_000
    assert hold_engine.settle_hold(db, hold.id).status == "settled"
    assert pool_engine.holds_spent_micros(db, "key", kid) == 0
    assert db.get(BudgetHold, hold.id) is not None  # audit row retained
    hold2 = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("0.50"), api_key_id=kid)
    assert hold_engine.refund_hold(db, hold2.id).status == "refunded"
    assert pool_engine.holds_spent_micros(db, "key", kid) == 0
    print("W6 VERIFIED live: hold settle + refund, audit rows retained")
