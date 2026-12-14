"""Phase 6 eval framework (6.4–6.6): hermetic engine + API tests.

All providers mocked / injected — no live models, no DB tables. Live
coverage stays behind BLOCKED skips (never fabricated).
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from tollms.api.evals import service as eval_service
from tollms.services.evals import (
    aggregate,
    attribute_failures,
    compare_runs,
    run_eval,
    score_case,
)
from tollms.services.evals import embedding_eval as ee
from tollms.services.evals import fixtures as fx
from tollms.services.evals import ocr_eval as oe
from tollms.services.evals.runner import CaseOutcome


# --- 6.4 scoring primitives ---

def test_score_case_matches():
    assert score_case({"match": "exact", "value": "hi"}, "hi").passed is True
    assert score_case({"match": "exact", "value": "hi"}, "bye").passed is False
    assert score_case({"match": "contains", "value": "hi"},
                      "oh hi there").passed is True
    assert score_case({"match": "gte", "value": 0.8}, 0.9).passed is True
    assert score_case({"match": "gte", "value": 0.8}, 0.5).passed is False
    judge = score_case({"match": "judge", "score": 0.7, "passed": True}, None)
    assert judge.passed is True and judge.score == pytest.approx(0.7)


def test_score_case_unknown_fails_closed():
    case = score_case({"match": "telepathy"}, "hi")
    assert case.passed is False and case.score == 0.0


def test_aggregate_rollup_and_empty():
    assert aggregate([]) == {"pass_rate": 0.0, "avg_score": 0.0, "n": 0}
    from tollms.services.evals.metrics import CaseScore
    agg = aggregate([CaseScore(True, 1.0, {}), CaseScore(False, 0.2, {})])
    assert agg == {"pass_rate": 0.5, "avg_score": pytest.approx(0.6), "n": 2}


# --- 6.4 runner (injected store + executor) ---

class _MemStore:
    """In-memory EvalStore: no PG, no models."""

    def __init__(self):
        self.items = [
            {"id": "i1", "expected": {"match": "exact", "value": "yes"}},
            {"id": "i2", "expected": {"match": "exact", "value": "no"}},
        ]
        self.scores = []
        self.completed = None

    def list_items(self, dataset_id):
        return self.items

    def record_score(self, score):
        self.scores.append(score)

    def complete_run(self, run_id, status, agg):
        self.completed = (run_id, status, agg)


def _executor(target_type, target_id, item):
    return CaseOutcome(actual="yes", latency_ms=3.0, trace_id="tr_1")


def test_run_eval_partial_and_rollup():
    store = _MemStore()
    summary = run_eval(store, _executor, run_id="r1", dataset_id="d1",
                       target_type="prompt_version", target_id="pv_1")
    assert summary.status == "partial"  # i1 passes, i2 fails
    assert summary.aggregate["n"] == 2
    assert len(summary.cases) == 2 and len(store.scores) == 2
    assert store.completed[1] == "partial"


def test_run_eval_executor_blowup_is_item_failure():
    store = _MemStore()

    def boom(tt, tid, item):
        raise RuntimeError("provider down")

    summary = run_eval(store, boom, run_id="r1", dataset_id="d1",
                       target_type="agent_version", target_id="av_1")
    assert summary.status == "failed"
    assert all(s["score"] == 0.0 for s in store.scores)


def test_run_eval_rejects_unknown_target():
    with pytest.raises(ValueError):
        run_eval(_MemStore(), _executor, run_id="r", dataset_id="d",
                 target_type="nope", target_id="x")


def test_run_targets_cover_required_dimensions():
    from tollms.services.evals.metrics import TARGET_TYPES
    for required in ("prompt_version", "agent_version", "tool_execution",
                     "ocr_quality", "retrieval_quality", "embedding_quality",
                     "guardrail", "model_behavior"):
        assert required in TARGET_TYPES


# --- 6.4 comparison + attribution ---

def test_compare_runs_verdict_and_flips():
    out = compare_runs({"pass_rate": 0.5, "avg_score": 0.5},
                       {"pass_rate": 0.75, "avg_score": 0.8},
                       [{"item_id": "a", "passed": False}],
                       [{"item_id": "a", "passed": True}])
    assert out["verdict"] == "better"
    assert out["delta_pass_rate"] == pytest.approx(0.25)
    assert out["n_flips"] == 1


def test_attribute_failures_groups_by_code():
    out = attribute_failures([
        {"item_id": "a", "error_code": "TIMEOUT"},
        {"item_id": "b", "error_code": "TIMEOUT"},
        {"item_id": "c", "error_code": "ASSERTION"}])
    assert out == {"total": 3, "by_code": {"TIMEOUT": 2, "ASSERTION": 1},
                   "examples": {"TIMEOUT": ["a", "b"], "ASSERTION": ["c"]}}


# --- 6.5 OCR eval ---

def test_ocr_cer_wer_known_values():
    assert oe.cer("kitten", "sitting") == pytest.approx(3 / 7)
    assert oe.cer("", "") == 0.0
    assert oe.wer("the cat sat", "the cat sat") == 0.0
    assert oe.wer("the cat", "the cat sat") == pytest.approx(1 / 3)


def test_ocr_completeness_and_reading_order():
    assert oe.completeness("Revenue grew", ["revenue", "grew"]) == 1.0
    assert oe.completeness("Revenue grew", ["revenue", "missing"]) == 0.5
    assert oe.completeness("anything", []) == 1.0
    assert oe.reading_order_score([1, 2, 3], [1, 2, 3]) == 1.0
    assert oe.reading_order_score([2, 1, 3], [1, 2, 3]) == pytest.approx(2 / 3)


def test_ocr_table_provenance_validity():
    exp = [{"rows": [["a", "b"], ["c", "d"]]}]
    got = [{"rows": [["a", "b"], ["c", "X"]]}]
    f1 = oe.table_fidelity(got, exp)
    assert f1["recall"] == pytest.approx(0.75)
    assert f1["precision"] == pytest.approx(0.75)
    assert oe.provenance_check(
        {"method": "ocr", "model": "m", "page_count": 1})["complete"] is True
    assert oe.provenance_check({})["missing"] == ["method", "model",
                                                 "page_count"]
    assert oe.validity_check({"text": "hi", "confidence": 0.9,
                              "pages": [1], "reading_order": [1]}) == {
        "valid": True, "issues": []}
    assert oe.validity_check({"text": "", "confidence": 9.0})["valid"] is False


def test_ocr_evaluate_case_pass_and_fail():
    good = oe.evaluate_ocr_case(
        {"text": "Gate B12 boards at 18:40", "confidence": 0.95,
         "pages": [1], "reading_order": [1],
         "provenance": {"method": "ocr", "model": "m", "page_count": 1}},
        fx.ocr_fixture("ocr-image-rotated")["expected"], latency_ms=120.0)
    assert good["passed"] is True and good["latency_ms"] == 120.0
    bad = oe.evaluate_ocr_case(
        {"text": "totally different words here", "confidence": 0.4,
         "pages": [1], "reading_order": [1],
         "provenance": {"method": "ocr", "model": "m", "page_count": 1}},
        fx.ocr_fixture("ocr-text-clean")["expected"])
    assert bad["passed"] is False and bad["cer"] > 0.1


def test_ocr_readiness_never_from_api_only():
    full = {"text": 9, "scanned": 9, "image": 9}
    assert oe.readiness(full, api_only=True, mean_cer=0.0)["readiness"] == \
        "insufficient-evidence"
    assert oe.readiness({"text": 9}, api_only=False)["readiness"] == \
        "insufficient-evidence"
    assert oe.readiness(full, api_only=False, mean_cer=0.02)["readiness"] == \
        "ready"
    assert oe.readiness(full, api_only=False, mean_cer=0.5)["readiness"] == \
        "not-ready"


def test_ocr_fixtures_cover_all_kinds():
    kinds = {f["kind"] for f in fx.OCR_FIXTURES}
    assert {"text", "scanned", "image"} <= kinds


# --- 6.6 embedding eval ---

def test_retrieval_metrics_known_values():
    ranked = ["d1", "d2", "d3"]
    rel = {"d1", "d3"}
    assert ee.recall_at_k(ranked, rel, 1) == 0.5
    assert ee.recall_at_k(ranked, rel, 5) == 1.0
    assert ee.precision_at_k(ranked, rel, 2) == 0.5
    assert ee.reciprocal_rank(["x", "d3"], rel) == pytest.approx(0.5)
    assert ee.reciprocal_rank(["x"], rel) == 0.0
    assert ee.ndcg_at_k(["d1", "d3"], rel, 2) == pytest.approx(1.0)


def test_retrieval_case_and_aggregate():
    case = ee.evaluate_retrieval_case(["doc-refund", "doc-shipping"],
                                      ["doc-refund", "doc-billing"],
                                      latency_ms=12.0, cost_usd=0.0001)
    assert case["recall@5"] == 0.5 and case["passed"] is True
    agg = ee.aggregate_retrieval([case, {**case, "passed": False}],
                                 elapsed_ms=100.0)
    assert agg["n"] == 2 and agg["pass_rate"] == 0.5
    assert agg["throughput_qps"] == pytest.approx(20.0)
    assert agg["total_cost_usd"] == pytest.approx(0.0002)


def test_compare_models_never_auto_replaces():
    out = ee.compare_models({"mrr": 0.5}, {"mrr": 0.9},
                            "qwen-default", "candidate-x")
    assert out["recommended_model"] == "candidate-x"
    assert out["requires_explicit_opt_in"] is True
    assert out["auto_replace"] is False
    slot = ee.describe_model_slot("qwen-default", "candidate-x")
    assert slot == {"platform_default": "qwen-default",
                    "configured": "candidate-x", "served_by": "configured"}
    assert ee.describe_model_slot("qwen-default", None)["served_by"] == \
        "platform_default"


# --- API service (hermetic fake PG store) ---

class _FakeEvalStore:
    def __init__(self):
        self.datasets = {}
        self.items = {}
        self.runs = {}

    def create_dataset(self, uid, oid, name):
        did = uuid.uuid4()
        self.datasets[did] = {"id": did, "name": name, "owner_user_id": uid,
                              "owner_org_id": oid, "item_count": 0,
                              "created_at": None, "updated_at": None}
        return self.datasets[did]

    def get_dataset(self, did, uid, oid):
        row = self.datasets.get(did)
        if row and (row["owner_user_id"], row["owner_org_id"]) != (uid, oid):
            return None
        return row

    def list_datasets(self, uid, oid, limit):
        return [r for r in self.datasets.values()
                if (r["owner_user_id"], r["owner_org_id"]) == (uid, oid)][:limit]

    def create_items(self, ds, items):
        ds = str(ds)  # run path passes str(dataset_id) to list_items
        out = []
        for it in items:
            iid = uuid.uuid4()
            out.append({"id": iid, "dataset_id": ds,
                        "input_ref": it["input_ref"], "expected": it["expected"],
                        "created_at": None})
        self.items.setdefault(ds, []).extend(out)
        for key, row in self.datasets.items():
            if str(key) == ds:
                row["item_count"] = len(self.items[ds])
        return out

    def list_items(self, ds):
        return list(self.items.get(str(ds), []))

    def create_run(self, ds, tt, tid):
        rid = uuid.uuid4()
        self.runs[rid] = {"id": rid, "dataset_id": ds, "target_type": tt,
                          "target_id": tid, "status": "queued",
                          "aggregate": None, "created_at": None,
                          "updated_at": None}
        return self.runs[rid]

    def get_run(self, rid, dataset_id=None, owner_user_id=None,
                owner_org_id=None, allow_unscoped=False):
        return self.runs.get(rid)

    def list_runs(self, ds, limit):
        return [r for r in self.runs.values()
                if str(r["dataset_id"]) == str(ds)][:limit]

    def complete_run(self, rid, status, agg):
        self.runs[uuid.UUID(str(rid))].update(status=status, aggregate=agg)

    def record_score(self, score):
        pass


def _svc(store):
    return {"store": store, "membership": lambda c, o: None}


def test_api_dataset_crud_and_404_oracle():
    from tollms.api.evals.schemas import DatasetCreate
    from tollms.core.exceptions import NotFoundError

    store = _FakeEvalStore()
    me = uuid.uuid4()
    row = eval_service.create_dataset(None, me, DatasetCreate(name="d1"),
                                      **_svc(store))
    assert row["name"] == "d1" and row["owner_user_id"] == me
    assert eval_service.get_dataset(None, me, row["id"], **_svc(store))["id"] == row["id"]
    assert eval_service.list_datasets(None, me, **_svc(store))[0]["id"] == row["id"]
    with pytest.raises(NotFoundError):  # stranger sees 404, never 403
        eval_service.get_dataset(None, uuid.uuid4(), row["id"], **_svc(store))
    with pytest.raises(NotFoundError):  # missing id is also 404
        eval_service.get_dataset(None, me, uuid.uuid4(), **_svc(store))


def test_api_items_bulk_limit():
    from tollms.api.evals.schemas import DatasetCreate, EvalItemCreate
    from tollms.core.exceptions import ValidationError

    store = _FakeEvalStore()
    me = uuid.uuid4()
    ds = eval_service.create_dataset(None, me, DatasetCreate(name="d"),
                                     **_svc(store))
    one = EvalItemCreate(input_ref="in", expected={"match": "exact",
                                                   "value": "x"})
    assert len(eval_service.add_items(None, me, ds["id"], [one],
                                      **_svc(store))) == 1
    with pytest.raises(ValidationError):
        eval_service.add_items(None, me, ds["id"], [one] * 501,
                               **_svc(store))


def test_api_run_queued_without_executor_executes_with_one():
    from tollms.api.evals.schemas import DatasetCreate, EvalItemCreate, RunCreate

    store = _FakeEvalStore()
    me = uuid.uuid4()
    ds = eval_service.create_dataset(None, me, DatasetCreate(name="d"),
                                     **_svc(store))
    eval_service.add_items(
        None, me, ds["id"],
        [EvalItemCreate(input_ref="q", expected={"match": "exact",
                                                 "value": "a"})],
        **_svc(store))
    queued = eval_service.start_run(
        None, me, ds["id"],
        RunCreate(target_type="prompt_version", target_id="pv_1"),
        **_svc(store))
    assert queued["status"] == "queued"  # worker path: row waits, 202 truthful
    done = eval_service.start_run(
        None, me, ds["id"],
        RunCreate(target_type="prompt_version", target_id="pv_1"), **_svc(store),
        execute_case=lambda tt, tid, item: CaseOutcome(actual="a"))
    assert done["status"] == "succeeded"
    assert done["aggregate"]["pass_rate"] == 1.0
    res = eval_service.get_results(None, me, done["id"], **_svc(store))
    assert res["aggregate"]["n"] == 1 and res["items"][0]["passed"] is True
    cmp_out = eval_service.compare_runs(None, me, done["id"], done["id"],
                                          **_svc(store))
    assert cmp_out["verdict"] == "tie"
    anal = eval_service.analyze_failures(None, me, done["id"], **_svc(store))
    assert anal["total"] == 0
    # mixed cases persist as "partial" verbatim — ck_eval_runs_status
    # carries the engine's terminal status plus queued/running.
    from tollms.api.evals.schemas import EvalItemCreate as _IC
    eval_service.add_items(None, me, ds["id"],
                           [_IC(input_ref="q2", expected={"match": "exact",
                                                           "value": "zzz"})],
                           **_svc(store))
    mixed = eval_service.start_run(
        None, me, ds["id"],
        RunCreate(target_type="agent_version", target_id="av_1"),
        **_svc(store),
        execute_case=lambda tt, tid, item: CaseOutcome(actual="zzz"))
    assert mixed["status"] == "partial"  # engine status persists verbatim
    assert mixed["aggregate"]["engine_status"] == "partial"
    assert mixed["aggregate"]["failures"] == 1


# --- routers (hermetic: stub auth + fake stores) ---

def _stub_user():
    import types

    return types.SimpleNamespace(id=uuid.uuid4())


def _router_client(monkeypatch):
    from tollms.core.deps import get_db
    from tollms.core.security import require_active_user
    from apps.platform_app.main import app

    fake = _FakeEvalStore()
    me = _stub_user()  # one identity per test: fresh uuid per request 404s
    monkeypatch.setattr(eval_service, "PgEvalStore", lambda db: fake)
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[require_active_user] = lambda: me
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_evals_router_crud_roundtrip(monkeypatch):
    for client in _router_client(monkeypatch):
        r = client.post("/api/v1/evals/datasets", json={"name": "e2e"})
        assert r.status_code == 201, r.text
        did = r.json()["id"]
        assert client.get("/api/v1/evals/datasets").status_code == 200
        assert client.get(f"/api/v1/evals/datasets/{did}").status_code == 200
        assert client.get("/api/v1/evals/datasets/00000000-0000-0000-0000-000000000000").status_code == 404
        r = client.post(f"/api/v1/evals/datasets/{did}/items",
                        json={"input_ref": "q",
                              "expected": {"match": "exact", "value": "a"}})
        assert r.status_code == 201, r.text
        r = client.post(f"/api/v1/evals/datasets/{did}/items",
                        json={"items": [{"input_ref": "q2", "expected": {
                            "match": "exact", "value": "b"}}] * 2})
        assert r.status_code == 201, r.text
        assert len(client.get(
            f"/api/v1/evals/datasets/{did}/items").json()["items"]) == 3
        r = client.post(f"/api/v1/evals/datasets/{did}/runs",
                        json={"target_type": "prompt_version",
                              "target_id": "pv_1"})
        assert r.status_code == 202, r.text
        rid = r.json()["run_id"]
        assert client.get(f"/api/v1/evals/runs/{rid}").status_code == 200
        assert client.get(
            f"/api/v1/evals/datasets/{did}/runs").status_code == 200
        assert client.get(
            f"/api/v1/evals/runs/{rid}/results").status_code == 200
        assert client.get(
            f"/api/v1/evals/runs/{rid}/failures").status_code == 200
        r = client.get("/api/v1/evals/runs/compare",
                       params={"base_id": rid, "candidate_id": rid})
        assert r.status_code == 200 and r.json()["verdict"] == "tie", r.text


@pytest.mark.skip(reason="BLOCKED: live model/provider execution for eval runs "
                         "needs managed credentials — never run hermetically.")
def test_live_eval_run_blocked():
    raise AssertionError("must stay skipped without live providers")


@pytest.mark.skip(reason="BLOCKED: live OCR inference (text/scanned/image) "
                         "needs the OCR model — API-only success proves "
                         "nothing about production readiness.")
def test_live_ocr_eval_blocked():
    raise AssertionError("must stay skipped without the OCR model")


@pytest.mark.skip(reason="BLOCKED: live embedding retrieval eval needs Qwen + "
                         "configured models with real vectors.")
def test_live_embedding_eval_blocked():
    raise AssertionError("must stay skipped without live embedding models")


def test_api_extended_target_type_422_loud_on_real_pg(
    client, db, user_factory,
) -> None:
    """CHECK-width gap CLOSED (memory_p6b): engine/API accept 9 target
    types and ck_eval_runs_target_type carries all 9 — extended types
    insert OK on real PG."""
    from tollms.api.evals.schemas import (
        DatasetCreate, EvalItemCreate, RunCreate)

    user = user_factory()
    me = uuid.UUID(user["id"])
    ds = eval_service.create_dataset(db, me, DatasetCreate(name="gap"))
    eval_service.add_items(
        db, me, ds["id"],
        [EvalItemCreate(input_ref="q",
                        expected={"match": "exact", "value": "a"})])
    run = eval_service.start_run(
        db, me, ds["id"],
        RunCreate(target_type="ocr_quality", target_id="ocr_1"),
        execute_case=lambda tt, tid, item: CaseOutcome(actual="a"))
    assert run["target_type"] == "ocr_quality"
    assert run["status"] == "succeeded"
    assert len(eval_service.list_runs(db, me, ds["id"])) == 1
