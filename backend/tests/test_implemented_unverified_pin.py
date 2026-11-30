"""Pin tests for IMPLEMENTED_UNVERIFIED matrix items (PRM-03/05, KB-08,
MEM-04/05, EVL-03/04). Each test proves enforcement/wiring ran — not just
code presence. Fakes stand in for model calls (wiring, not quality).

Isolated runs use TOLLMS_TEST_DB=tollms_test_verify + VALKEY_DB=12.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from tollms.models.prompt_logging import PromptLog


# --- shared prompt/gateway fakes -------------------------------------------

class _CountingAdapter:
    calls = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def chat(self, messages, tools=None, tool_choice=None):
        from tollms.services.gateway.adapters.base import ChatResult

        type(self).calls += 1
        return ChatResult(text="Hello", prompt_tokens=8, completion_tokens=5,
                          total_tokens=13)


@pytest.fixture()
def _counting_provider(monkeypatch):
    from tollms.api.gateway import tree_service as gateway_service

    _CountingAdapter.calls = 0
    monkeypatch.setattr(gateway_service, "build_adapter",
                        lambda *a, **k: _CountingAdapter())
    return _CountingAdapter


@pytest.fixture()
def _sync_promptlog(monkeypatch):
    from tollms.services.prompt_logging import queue as promptlog_queue

    monkeypatch.setattr(promptlog_queue, "running", lambda: False)


def _template(client, name="summarize", **kw):
    r = client.post("/api/v1/prompts", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _version(client, tid, user_template="Summarize: {{ticket}}", **kw):
    r = client.post(f"/api/v1/prompts/{tid}/versions",
                    json={"user_template": user_template, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _publish(client, tid, version_no):
    r = client.post(f"/api/v1/prompts/{tid}/publish",
                    json={"version_no": version_no})
    assert r.status_code == 200, r.text
    return r.json()


def _prompt_stack(client, user_factory, provider_factory, model_factory):
    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"])
    tid = _template(client)["id"]
    _version(client, tid)
    _publish(client, tid, 1)
    _version(client, tid, user_template="Short: {{ticket}}")
    _publish(client, tid, 2)
    r = client.put("/api/v1/prompt-logs/settings",
                   json={"enabled": True, "mode": "global",
                         "capture_input": True, "capture_output": True})
    assert r.status_code == 200, r.text
    return tid, model


# --- PRM-03: test/compare billed through the gateway ------------------------

def test_prm03_test_compare_billed_and_reconciled(
    client, db, user_factory, provider_factory, model_factory,
    _counting_provider, _sync_promptlog, monkeypatch,
) -> None:
    """Fake adapter counts calls (gateway dispatch ran); reconcile spy +
    PromptLog ledger prove billing was captured, not bypassed."""
    from tollms.api.gateway import chat_service as gateway_service

    reconciled = []
    orig_reconcile = gateway_service._reconcile_chat_usage

    def _spy(db_, ctx, provider, model, tokens, breakdown, request_id, org_cap):
        reconciled.append((tokens.prompt + tokens.completion,
                           breakdown.total_cost))
        return orig_reconcile(db_, ctx, provider, model, tokens, breakdown,
                              request_id, org_cap)

    monkeypatch.setattr(gateway_service, "_reconcile_chat_usage", _spy)
    tid, model = _prompt_stack(client, user_factory, provider_factory,
                               model_factory)

    payload = {"variables": {"ticket": "outage"}, "model_id": model["id"]}
    r = client.post(f"/api/v1/prompts/{tid}/test", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == "Hello"
    assert body["tokens"] == {"in": 8, "out": 5}
    assert body["cost_usd"] == pytest.approx(8 * 2.5 / 1e6 + 5 * 10 / 1e6)
    assert body["prompt_log_id"] is not None and body["trace_id"]

    assert _counting_provider.calls == 1  # generation went through the gate
    assert len(reconciled) == 1  # usage reconciled (budget accounting ran)
    assert reconciled[0][0] == 13 and float(reconciled[0][1]) > 0

    row = db.scalar(select(PromptLog).where(
        PromptLog.request_id == body["trace_id"]))
    assert row is not None and row.model_id == uuid.UUID(model["id"])
    assert float(row.total_cost or 0) == pytest.approx(body["cost_usd"])

    r = client.post(f"/api/v1/prompts/{tid}/compare",
                    json={"a_version_no": 1, "b_version_no": 2, **payload})
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"a", "b"}
    assert _counting_provider.calls == 3  # one test + two compare legs
    assert len(reconciled) == 3


def test_prm03_allowlist_deny_blocks_before_provider(
    client, db, user_factory, provider_factory, model_factory,
    _counting_provider, _sync_promptlog,
) -> None:
    """Key-policy deny fires before any provider I/O (adapter never called)."""
    tid, model = _prompt_stack(client, user_factory, provider_factory,
                               model_factory)
    keys = client.get("/api/v1/keys").json()
    items = keys["items"] if isinstance(keys, dict) else keys
    primary = next(k for k in items if k.get("is_primary"))
    # Second model on the same provider; restrict the key to it only.
    models = client.get("/api/v1/models").json()
    prov_id = next(m for m in models if m["id"] == model["id"])["provider_id"]
    other = model_factory(prov_id, model_id="other-model", name="Other")
    r = client.put(f"/api/v1/keys/{primary['id']}/model-permissions",
                   json=[{"model_id": other["id"]}])
    assert r.status_code == 200, r.text

    before = _counting_provider.calls
    r = client.post(f"/api/v1/prompts/{tid}/test",
                    json={"variables": {"ticket": "x"},
                          "model_id": model["id"]})
    assert r.status_code == 403, r.text
    assert _counting_provider.calls == before  # gate ran, provider untouched
    r = client.post(f"/api/v1/prompts/{tid}/compare",
                    json={"a_version_no": 1, "b_version_no": 2,
                          "variables": {"ticket": "x"},
                          "model_id": model["id"]})
    assert r.status_code == 403, r.text
    assert _counting_provider.calls == before


def test_prm03_guardrail_block_withholds_output(
    client, user_factory, provider_factory, model_factory,
    _counting_provider, _sync_promptlog, monkeypatch,
) -> None:
    """Post-generation guardrail block enforced (403) even though the fake
    provider already answered — the block path, not a bypass, decided."""
    from tollms.api.gateway import chat_service as gateway_service

    monkeypatch.setattr(gateway_service, "_guardrail_post",
                        lambda *a, **k: "blocked")
    tid, model = _prompt_stack(client, user_factory, provider_factory,
                               model_factory)
    r = client.post(f"/api/v1/prompts/{tid}/test",
                    json={"variables": {"ticket": "x"},
                          "model_id": model["id"]})
    assert r.status_code == 403, r.text
    assert _counting_provider.calls == 1


# --- PRM-05: prompt_associations agent refs ----------------------------------

def _agent(client, name="pin-agent"):
    r = client.post("/api/v1/agents", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _agent_version(client, agent_id):
    body = {"model_config": {"mode": "explicit", "model_id": "mock-model"},
            "execution_limits": {"max_iterations": 5, "max_tool_calls": 3,
                                 "max_cost_usd": 1.0, "max_duration_s": 60},
            "instructions": "be helpful"}
    r = client.post(f"/api/v1/agents/{agent_id}/versions", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_prm05_bind_resolve_render_latest_wins(
    client, user_factory,
) -> None:
    user_factory()
    tid = _template(client, name="sys")["id"]
    _version(client, tid, system_text="You are {{role}}.",
             user_template="Do: {{task}}")
    v1 = _publish(client, tid, 1)
    assert v1["current_version_no"] == 1
    agent = _agent(client)
    aver = _agent_version(client, agent["id"])

    ver_rows = client.get(f"/api/v1/prompts/{tid}/versions").json()
    v1_id = next(v["id"] for v in ver_rows if v["version_no"] == 1)
    r = client.post("/api/v1/prompts/associations",
                    json={"prompt_version_id": v1_id,
                          "agent_version_id": aver["id"], "slot": "system"})
    assert r.status_code == 201, r.text
    assert r.json()["version_no"] == 1 and r.json()["slot"] == "system"

    # Same triple twice conflicts (ledger, no dup rows).
    r = client.post("/api/v1/prompts/associations",
                    json={"prompt_version_id": v1_id,
                          "agent_version_id": aver["id"], "slot": "system"})
    assert r.status_code == 409, r.text

    r = client.get("/api/v1/prompts/associations",
                   params={"agent_version_id": aver["id"], "slot": "system"})
    assert r.status_code == 200, r.text
    assert r.json()["prompt_version_id"] == v1_id

    r = client.post("/api/v1/prompts/agent-slots/render",
                    json={"agent_version_id": aver["id"], "slot": "system",
                          "variables": {"role": "concise", "task": "summarize"}})
    assert r.status_code == 200, r.text
    assert r.json() == {"system_text": "You are concise.",
                        "user_text": "Do: summarize", "missing": []}

    # Unbound slots 404 (oracle).
    r = client.get("/api/v1/prompts/associations",
                   params={"agent_version_id": aver["id"], "slot": "nope"})
    assert r.status_code == 404, r.text

    # Binding a newer published version moves resolution (latest wins).
    _version(client, tid, system_text="V2 {{role}}.",
             user_template="Do2: {{task}}")
    _publish(client, tid, 2)
    ver_rows = client.get(f"/api/v1/prompts/{tid}/versions").json()
    v2_id = next(v["id"] for v in ver_rows if v["version_no"] == 2)
    r = client.post("/api/v1/prompts/associations",
                    json={"prompt_version_id": v2_id,
                          "agent_version_id": aver["id"], "slot": "system"})
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/prompts/agent-slots/render",
                    json={"agent_version_id": aver["id"], "slot": "system",
                          "variables": {"role": "x", "task": "y"}})
    assert r.status_code == 200 and r.json()["system_text"] == "V2 x.", r.text


def test_prm05_publish_rejects_unknown_or_stale_template(
    client, user_factory,
) -> None:
    from tollms.models.prompts import PromptAssociation

    user_factory()
    tid = _template(client, name="bound")["id"]
    _version(client, tid, user_template="Hi {{name}}")
    _publish(client, tid, 1)
    agent = _agent(client)
    aver = _agent_version(client, agent["id"])
    ver_rows = client.get(f"/api/v1/prompts/{tid}/versions").json()
    v1_id = next(v["id"] for v in ver_rows if v["version_no"] == 1)

    # Unknown prompt version / agent version are 404-oracle at bind.
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": str(uuid.uuid4()),
                             "agent_version_id": aver["id"],
                             "slot": "s"}).status_code == 404
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": v1_id,
                             "agent_version_id": str(uuid.uuid4()),
                             "slot": "s"}).status_code == 404

    # Draft versions cannot be bound; dangling agent refs rejected at write.
    _version(client, tid, user_template="Draft {{name}}")
    ver_rows = client.get(f"/api/v1/prompts/{tid}/versions").json()
    draft_id = next(v["id"] for v in ver_rows if v["status"] == "draft")
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": draft_id,
                             "agent_version_id": aver["id"],
                             "slot": "s"}).status_code == 422
    assert client.post(
        f"/api/v1/prompts/{tid}/versions",
        json={"user_template": "Ref {{x}}",
              "agent_version_id": str(uuid.uuid4())}).status_code == 404

    # Valid binding publishes fine...
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": v1_id,
                             "agent_version_id": aver["id"],
                             "slot": "main"}).status_code == 201
    assert client.post(f"/api/v1/agents/{agent['id']}/publish",
                       json={"version_no": 1}).status_code == 200

    # ...but once the template is gone the agent publish fails loudly.
    assert client.delete(f"/api/v1/prompts/{tid}").status_code == 204
    r = client.post(f"/api/v1/agents/{agent['id']}/publish",
                    json={"version_no": 1})
    assert r.status_code == 422, r.text


# --- KB-08: retrieval eval harness --------------------------------------------

def test_kb08_retrieval_eval_computed_and_persisted(db, user_factory) -> None:
    from tollms.api.evals import service as eval_service
    from tollms.api.evals.schemas import (
        DatasetCreate, EvalItemCreate, RunCreate)
    from tollms.services.evals import embedding_eval as ee
    from tollms.services.evals.runner import CaseOutcome
    from tollms.services.kb import eval as kbeval

    async def _run():
        items = [
            kbeval.EvalItem(query="q1",
                            relevant_chunk_ids=frozenset({"c1", "c2"})),
            kbeval.EvalItem(query="q2",
                            relevant_chunk_ids=frozenset({"c5"})),
        ]

        async def fake_retrieve(q: str) -> list[str]:
            return {"q1": ["c1", "c9", "c8"],
                    "q2": ["c9", "c5"]}[q]

        report = await kbeval.run_eval(items, fake_retrieve, k=5)
        # GraphRAG multi-hop is rejected, never silently zero-scored.
        with pytest.raises(Exception):
            await kbeval.run_eval(
                [kbeval.EvalItem(query="q", relevant_chunk_ids=frozenset({"c"}),
                                 multi_hop=True)], fake_retrieve, k=5)
        return report

    report = asyncio.run(_run())
    assert report.n == 2
    assert report.recall_at_k == pytest.approx(0.75)
    assert report.mrr == pytest.approx(0.75)
    assert report.precision_at_k == pytest.approx((1 / 3 + 1 / 2) / 2)
    assert report.citation_accuracy == pytest.approx((1 / 3 + 1 / 2) / 2)
    assert report.latency_mean_ms >= 0 and report.latency_p50_ms >= 0
    doc = report.to_dict()
    for key in ("recall_at_k", "precision_at_k", "mrr", "citation_accuracy",
                "latency_mean_ms", "latency_p50_ms"):
        assert key in doc, key

    # Persisted path: eval service run with a retrieval target.
    user = user_factory()
    uid = uuid.UUID(user["id"])
    ds = eval_service.create_dataset(db, uid, DatasetCreate(name="kb-pin"))
    eval_service.add_items(
        db, uid, ds["id"],
        [EvalItemCreate(input_ref="q1",
                        expected={"match": "contains", "value": "c1"}),
         EvalItemCreate(input_ref="q2",
                        expected={"match": "contains", "value": "c5"})])

    def execute_case(target_type, target_id, item):
        ranked = {"q1": ["c1", "c9", "c8"], "q2": ["c9", "c5"]}[
            item["input_ref"]]
        bundle = ee.evaluate_retrieval_case(ranked, [item["expected"]["value"]])
        assert bundle["recall@5"] >= 0.5  # harness numbers computed per case
        return CaseOutcome(actual=",".join(ranked))

    run = eval_service.start_run(
        db, uid, ds["id"],
        RunCreate(target_type="retrieval_quality", target_id="kb-pin"),
        execute_case=execute_case)
    assert run["status"] == "succeeded", run
    assert run["target_type"] == "retrieval_quality"
    agg = run["aggregate"]
    assert agg["n"] == 2 and agg["pass_rate"] == 1.0
    assert len(agg["cases"]) == 2  # embedded case list persisted with the run
    res = eval_service.get_results(db, uid, run["id"])
    assert res["aggregate"]["pass_rate"] == 1.0 and len(res["items"]) == 2


# --- MEM-04: vector mapping rows + recall -------------------------------------

@pytest.fixture()
def _embed_default(db):
    from tollms.core.config import get_settings

    from tollms.models.embedding_models import EmbeddingModel

    row = EmbeddingModel(model_key=get_settings().embedding_platform_default,
                         provider="local", dimensions=8, status="active")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_mem04_fact_queues_mapping_and_recall_works(
    client, db, user_factory, _embed_default,
) -> None:
    from tollms.models.embedding_mappings import MemoryFactEmbedding

    user = user_factory()
    r = client.post("/api/v1/memory",
                    json={"scope_type": "user", "scope_id": user["id"],
                          "content": "loves espresso", "importance": 0.8})
    assert r.status_code == 201, r.text
    fid = uuid.UUID(r.json()["id"])

    maps = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == fid)).all()
    assert len(maps) == 1  # exactly one queued point row for the fact
    assert maps[0].embedding_model_id == _embed_default.id
    assert maps[0].collection_name == \
        f"memory_facts__{_embed_default.model_key}"
    assert maps[0].indexing_status == "queued"

    rec = client.post("/api/v1/memory/recall-preview",
                      json={"scope_type": "user", "scope_id": user["id"],
                            "query": "espresso"})
    assert rec.status_code == 200, rec.text
    hits = rec.json()["hits"]
    assert len(hits) == 1 and hits[0]["fact_id"] == str(fid)
    assert hits[0]["content"] == "loves espresso"


# --- MEM-05: lifecycle pipeline -------------------------------------------------

def test_mem05_validate_and_importance_ordering(
    client, user_factory, _embed_default,
) -> None:
    user = user_factory()
    bad = client.post("/api/v1/memory",
                      json={"scope_type": "user",
                            "scope_id": str(uuid.uuid4()),
                            "content": "nope"})
    assert bad.status_code == 404  # cross-scope is oracle, never leak
    assert client.post("/api/v1/memory",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "content": "medical note",
                             "sensitive": True}).status_code == 422

    lo = client.post("/api/v1/memory",
                     json={"scope_type": "user", "scope_id": user["id"],
                           "content": "alpha beta", "importance": 0.3})
    hi = client.post("/api/v1/memory",
                     json={"scope_type": "user", "scope_id": user["id"],
                           "content": "alpha gamma", "importance": 0.9})
    assert lo.status_code == 201 and hi.status_code == 201, (lo.text, hi.text)
    hits = client.post("/api/v1/memory/recall-preview",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "query": "alpha"}).json()["hits"]
    assert [h["fact_id"] for h in hits] == [hi.json()["id"], lo.json()["id"]]


def test_mem05_expiry_sweep_marks_expired(
    client, db, user_factory, _embed_default,
) -> None:
    from tollms.api.memory import service as memory_service

    user = user_factory()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    r = client.post("/api/v1/memory",
                    json={"scope_type": "user", "scope_id": user["id"],
                          "content": "short-lived note", "expires_at": past})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    assert client.post("/api/v1/memory/recall-preview",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "query": "short-lived"}).json()["hits"] == []
    assert memory_service.sweep_expired_memory(db) == 1
    assert memory_service.sweep_expired_memory(db) == 0  # idempotent
    assert client.get(f"/api/v1/memory/{fid}").status_code == 404


def test_mem05_correction_supersedes_and_consent_gates(
    client, user_factory, _embed_default,
) -> None:
    user = user_factory()
    fid = client.post("/api/v1/memory",
                      json={"scope_type": "user", "scope_id": user["id"],
                            "content": "lives in Berlin"}).json()["id"]
    new = client.post(f"/api/v1/memory/{fid}/correct",
                      json={"content": "lives in Lisbon"})
    assert new.status_code == 201, new.text
    assert new.json()["supersedes_id"] == fid
    assert client.get(f"/api/v1/memory/{fid}").json()["status"] == "corrected"
    # Only the head is correctable; history is immutable.
    assert client.post(f"/api/v1/memory/{fid}/correct",
                       json={"content": "lives in Rome"}).status_code == 422
    hits = client.post("/api/v1/memory/recall-preview",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "query": "lives"}).json()["hits"]
    assert [h["fact_id"] for h in hits] == [new.json()["id"]]

    # Sensitive facts need explicit consent at write AND at recall.
    base = {"scope_type": "user", "scope_id": user["id"],
            "content": "medical note", "sensitive": True}
    assert client.post("/api/v1/memory", json=base).status_code == 422
    r = client.post("/api/v1/memory", json={**base, "consent": True})
    assert r.status_code == 201, r.text
    q = {"scope_type": "user", "scope_id": user["id"], "query": "medical"}
    assert client.post("/api/v1/memory/recall-preview",
                       json=q).json()["hits"] == []
    gated = client.post("/api/v1/memory/recall-preview",
                        json={**q, "include_sensitive": True}).json()["hits"]
    assert gated == []
    opened = client.post("/api/v1/memory/recall-preview",
                         json={**q, "include_sensitive": True,
                               "consent": True}).json()
    assert len(opened["hits"]) == 1


# --- EVL-03: OCR eval harness ---------------------------------------------------

def test_evl03_ocr_eval_metrics_persisted_and_gate_holds(db, user_factory) -> None:
    from tollms.api.evals import service as eval_service
    from tollms.api.evals.schemas import (
        DatasetCreate, EvalItemCreate, RunCreate)
    from tollms.services.evals import fixtures as fx
    from tollms.services.evals import ocr_eval as oe
    from tollms.services.evals.runner import CaseOutcome

    for fix in fx.OCR_FIXTURES:
        exp = fix["expected"]
        predicted = {
            "text": exp["text"],
            "confidence": 0.95,
            "pages": list(range(1, len(exp.get("reading_order", [1])) + 1)),
            "reading_order": exp.get("reading_order", [1]),
            "tables": exp.get("tables", []),
            "provenance": {"method": "ocr", "model": "pin",
                           "page_count": len(exp.get("reading_order", [1]))},
        }
        case = oe.evaluate_ocr_case(predicted, exp, latency_ms=42.0)
        assert case["passed"] is True, (fix["fixture_id"], case)
        assert case["cer"] == 0.0 and case["wer"] == 0.0
        assert case["completeness"] == 1.0
        assert case["latency_ms"] == 42.0
        assert case["score"] == pytest.approx(1.0)

    # Perfect scores still cannot claim production readiness without
    # multi-fixture coverage (gate holds on the fixture run too).
    gate = oe.readiness({"text": 1, "scanned": 1, "image": 1}, api_only=False)
    assert gate["readiness"] == "insufficient-evidence"

    user = user_factory()
    uid = uuid.UUID(user["id"])
    ds = eval_service.create_dataset(db, uid, DatasetCreate(name="ocr-pin"))
    eval_service.add_items(
        db, uid, ds["id"],
        [EvalItemCreate(input_ref=f["fixture_id"],
                        expected={"match": "exact",
                                  "value": f["expected"]["text"]})
         for f in fx.OCR_FIXTURES])

    def execute_case(target_type, target_id, item):
        ref = fx.ocr_fixture(item["input_ref"])["expected"]["text"]
        return CaseOutcome(actual=ref)  # PLUMBING-ONLY fake OCR transcript

    run = eval_service.start_run(
        db, uid, ds["id"],
        RunCreate(target_type="ocr_quality", target_id="ocr-pin"),
        execute_case=execute_case)
    assert run["status"] == "succeeded", run
    assert run["aggregate"]["n"] == len(fx.OCR_FIXTURES)
    assert run["aggregate"]["pass_rate"] == 1.0
    assert len(run["aggregate"]["cases"]) == len(fx.OCR_FIXTURES)


# --- EVL-04: embedding eval harness (recommendation-only) -------------------------

def test_evl04_embedding_eval_metrics_and_recommendation_only(
    db, user_factory,
) -> None:
    from tollms.api.evals import service as eval_service
    from tollms.api.evals.schemas import (
        DatasetCreate, EvalItemCreate, RunCreate)
    from tollms.services.evals import embedding_eval as ee
    from tollms.services.evals import fixtures as fx
    from tollms.services.evals.runner import CaseOutcome

    per_case = []
    for fix in fx.RETRIEVAL_FIXTURES:
        ranked = list(fix["relevant_ids"]) + [
            c for c in fix["corpus_ids"] if c not in fix["relevant_ids"]]
        case = ee.evaluate_retrieval_case(
            ranked, fix["relevant_ids"], latency_ms=12.0, cost_usd=0.0001)
        assert case["recall@5"] == 1.0, fix["fixture_id"]
        assert case["mrr"] == 1.0, fix["fixture_id"]
        assert case["passed"] is True
        per_case.append(case)
    agg = ee.aggregate_retrieval(per_case, elapsed_ms=100.0)
    assert agg["n"] == len(fx.RETRIEVAL_FIXTURES)
    assert agg["pass_rate"] == 1.0
    assert agg["throughput_qps"] == pytest.approx(len(per_case) / 0.1)
    assert agg["total_cost_usd"] == pytest.approx(0.0001 * len(per_case))

    rec = ee.compare_models({"mrr": 0.5}, {"mrr": 0.9},
                            "qwen-default", "candidate-x")
    assert rec["recommended_model"] == "candidate-x"
    assert rec["requires_explicit_opt_in"] is True  # never auto-applied
    assert rec["auto_replace"] is False  # no auto-replace path exists
    slot = ee.describe_model_slot("qwen-default", "candidate-x")
    assert slot["served_by"] == "configured"
    assert ee.describe_model_slot("qwen-default", None)["served_by"] == \
        "platform_default"

    # Persisted run: metrics recorded on the run header, nothing re-pinned.
    user = user_factory()
    uid = uuid.UUID(user["id"])
    ds = eval_service.create_dataset(db, uid,
                                     DatasetCreate(name="emb-pin"))
    eval_service.add_items(
        db, uid, ds["id"],
        [EvalItemCreate(input_ref=f["fixture_id"],
                        expected={"match": "contains",
                                  "value": f["relevant_ids"][0]})
         for f in fx.RETRIEVAL_FIXTURES])

    def execute_case(target_type, target_id, item):
        fix = fx.retrieval_fixture(item["input_ref"])
        ranked = list(fix["relevant_ids"]) + [
            c for c in fix["corpus_ids"] if c not in fix["relevant_ids"]]
        return CaseOutcome(actual=",".join(ranked))

    run = eval_service.start_run(
        db, uid, ds["id"],
        RunCreate(target_type="embedding_quality", target_id="emb-pin"),
        execute_case=execute_case)
    assert run["status"] == "succeeded", run
    assert run["aggregate"]["n"] == len(fx.RETRIEVAL_FIXTURES)
    assert run["aggregate"]["pass_rate"] == 1.0
    assert len(run["aggregate"]["cases"]) == len(fx.RETRIEVAL_FIXTURES)


# --- Stage 8 H2: slot validation reads only the LIVE binding per slot -----

def test_prm05_validate_ignores_superseded_history(client, user_factory) -> None:
    """Agent publish checks the latest binding per slot; stale history rows
    (archived after a rebind) no longer fail the gate, while a stale LIVE
    binding still fails closed."""
    user_factory()
    tid = _template(client, name="slot-live")["id"]
    _version(client, tid, user_template="V1 {{x}}")
    _publish(client, tid, 1)
    _version(client, tid, user_template="V2 {{x}}")
    _publish(client, tid, 2)
    ver_rows = client.get(f"/api/v1/prompts/{tid}/versions").json()
    v1_id = next(v["id"] for v in ver_rows if v["version_no"] == 1)
    v2_id = next(v["id"] for v in ver_rows if v["version_no"] == 2)

    # History (v1) + live (v2) on one slot: publish succeeds.
    agent = _agent(client, name="slot-gate")
    aver = _agent_version(client, agent["id"])
    for vid in (v1_id, v2_id):
        r = client.post("/api/v1/prompts/associations",
                        json={"prompt_version_id": vid,
                              "agent_version_id": aver["id"], "slot": "main"})
        assert r.status_code == 201, r.text
    assert client.post(f"/api/v1/agents/{agent['id']}/publish",
                       json={"version_no": 1}).status_code == 200

    # Archive the SUPERSEDED v1: a fresh agent binding the live v2 still
    # publishes (history ignored, untouched in the ledger).
    assert client.post(f"/api/v1/prompts/{tid}/archive",
                       json={"version_no": 1}).status_code == 200
    agent2 = _agent(client, name="slot-gate-2")
    aver2 = _agent_version(client, agent2["id"])
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": v2_id,
                             "agent_version_id": aver2["id"],
                             "slot": "main"}).status_code == 201
    assert client.post(f"/api/v1/agents/{agent2['id']}/publish",
                       json={"version_no": 1}).status_code == 200

    # Bind v2 while live, then archive it: the LIVE binding is stale, so
    # publish fails closed (422).
    agent3 = _agent(client, name="slot-gate-3")
    aver3 = _agent_version(client, agent3["id"])
    assert client.post("/api/v1/prompts/associations",
                       json={"prompt_version_id": v2_id,
                             "agent_version_id": aver3["id"],
                             "slot": "main"}).status_code == 201
    assert client.post(f"/api/v1/prompts/{tid}/archive",
                       json={"version_no": 2}).status_code == 200
    r = client.post(f"/api/v1/agents/{agent3['id']}/publish",
                    json={"version_no": 1})
    assert r.status_code == 422, r.text


def test_pre_upgrade_orphan_check_sql_valid(db) -> None:
    """Stage 8 M8: the deployment guide's orphan-check query runs and finds
    zero rows on a clean database (read-only contract test)."""
    from sqlalchemy import text as _text

    rows = list(db.execute(_text(
        "SELECT a.id, a.agent_version_id, a.slot, a.prompt_version_id,"
        " v.status AS version_status, v.template_id,"
        " t.is_deleted AS template_deleted, av.id AS agent_version_id_ok"
        " FROM prompt_associations a"
        " LEFT JOIN prompt_versions v ON v.id = a.prompt_version_id"
        " LEFT JOIN prompt_templates t ON t.id = v.template_id"
        " LEFT JOIN agent_versions av ON av.id = a.agent_version_id"
        " WHERE v.id IS NULL OR v.status <> 'published'"
        " OR t.id IS NULL OR t.is_deleted OR av.id IS NULL"
    )))
    assert rows == []
