"""Eval run orchestration. ORM-agnostic: PG access via injected ``EvalStore``,
per-case execution via an injected executor callable (mocked in tests, a
worker-supplied backend live). Never imports ``models/`` or ``api/``."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from tollms.services.evals.metrics import CaseScore, aggregate, score_case

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CaseOutcome:
    """Executor result for one item: raw ``actual`` + optional error info."""
    actual: Any = None
    error_code: str | None = None
    error: str | None = None
    latency_ms: float | None = None
    trace_id: str | None = None
    prompt_log_id: str | None = None
    detail: dict[str, Any] | None = None


@dataclass
class RunSummary:
    run_id: str
    status: str  # succeeded | failed | partial
    aggregate: dict[str, Any]
    failures: list[dict[str, Any]] = field(default_factory=list)
    cases: list[dict[str, Any]] = field(default_factory=list)


class EvalStore(Protocol):
    """PG callable bundle (``services.evals.store.PgEvalStore``; raw SQL today)."""

    def list_items(self, dataset_id: str) -> list[dict[str, Any]]: ...
    def record_score(self, score: dict[str, Any]) -> None: ...
    def complete_run(self, run_id: str, status: str, aggregate: dict[str, Any]) -> None: ...


MAX_EMBEDDED_CASES = 500


def embed_summary(summary: RunSummary) -> tuple[str, dict[str, Any]]:
    """Terminal status + persisted aggregate for one finished run.

    The case list embeds inline (truncated) so ref-less runs still read back
    via ``results``; per-case Score rows (attribution) sink separately via
    ``record_score``. Shared by the inline path (api service) and the
    scheduler worker — one shape, no drift.
    """
    aggregate = {**summary.aggregate, "engine_status": summary.status,
                 "cases": summary.cases[:MAX_EMBEDDED_CASES],
                 "cases_truncated": len(summary.cases) > MAX_EMBEDDED_CASES}
    return summary.status, aggregate


def run_eval(
    store: EvalStore,
    execute_case,  # (target_type, target_id, item) -> CaseOutcome
    *,
    run_id: str,
    dataset_id: str,
    target_type: str,
    target_id: str,
) -> RunSummary:
    """Execute every item, sink per-case scores (Score-compatible dicts),
    complete the run. One bad item never fails the batch (partial)."""
    from tollms.services.evals.metrics import TARGET_TYPES

    if target_type not in TARGET_TYPES:
        raise ValueError(f"unknown target_type {target_type!r}")
    items = store.list_items(dataset_id)
    scores: list[CaseScore] = []
    failures: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    for item in items:
        expected = item.get("expected") or {}
        if expected.get("match") == "judge":
            # Caller-supplied judge verdict: never synthesize or require an
            # execution actual; the judge score/passed fields are the input.
            outcome = CaseOutcome(actual=None)
        else:
            try:
                outcome = execute_case(target_type, target_id, item)
            except Exception as exc:  # executor blew up: item-level failure
                logger.warning("eval case failed: %s", exc)
                outcome = CaseOutcome(error_code="EXECUTOR_ERROR",
                                      error=str(exc)[:500])
        if outcome.error_code or outcome.error:
            scores.append(CaseScore(False, 0.0, {"error": outcome.error or ""}))
            failures.append({"item_id": item.get("id"),
                             "error_code": outcome.error_code or "ERROR",
                             "error": (outcome.error or "")[:500]})
            case_detail = dict(outcome.detail or {})
            cases.append({"item_id": item.get("id"), "passed": False,
                          "score": 0.0,
                          "error_code": outcome.error_code or "ERROR",
                          "latency_ms": outcome.latency_ms,
                          "trace_id": outcome.trace_id,
                          **({"detail": case_detail} if case_detail else {})})
            store.record_score({
                "run_id": run_id, "item_id": item.get("id"), "passed": False,
                "score": 0.0, "error_code": outcome.error_code or "ERROR",
                "trace_id": outcome.trace_id,
                "prompt_log_id": outcome.prompt_log_id})
            continue
        case = score_case(item.get("expected") or {}, outcome.actual)
        scores.append(case)
        merged_detail = {**(outcome.detail or {}), **case.detail}
        store.record_score({
            "run_id": run_id, "item_id": item.get("id"),
            "passed": case.passed, "score": case.score,
            "detail": merged_detail, "latency_ms": outcome.latency_ms,
            "trace_id": outcome.trace_id,
            "prompt_log_id": outcome.prompt_log_id})
        cases.append({"item_id": item.get("id"), "passed": case.passed,
                      "score": case.score, "detail": merged_detail,
                      "latency_ms": outcome.latency_ms,
                      "trace_id": outcome.trace_id})
        if not case.passed:
            failures.append({"item_id": item.get("id"), "error_code": "ASSERTION",
                             "detail": case.detail})
    agg = aggregate(scores)
    if not items:
        status = "failed"
    elif not failures:
        status = "succeeded"
    elif len(failures) < len(items):
        status = "partial"
    else:
        status = "failed"
    agg = {**agg, "failures": len(failures)}
    store.complete_run(run_id, status, agg)
    return RunSummary(run_id=run_id, status=status, aggregate=agg,
                      failures=failures, cases=cases)
