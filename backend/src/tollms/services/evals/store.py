"""Shared PG eval store for the inline api path and the durable worker.

``list_items`` / ``record_score`` / ``complete_run`` — the runner
``EvalStore`` protocol — live here exactly once (raw SQL over the canonical
eval tables, per-case Score attribution). ``api.evals.service.PgEvalStore``
inherits these and adds the dataset/run CRUD; the worker's claim/reclaim
SQL stays worker-owned in ``worker.py``. services/ never imports tollms.api.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class PgEvalStore:
    """Runner EvalStore over the canonical eval tables (ERD §§27–29)."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_items(self, dataset_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(text(
            "SELECT id, dataset_id, input_ref, expected, created_at "
            "FROM eval_items WHERE dataset_id = :ds ORDER BY created_at"),
            {"ds": dataset_id}).mappings().all()
        return [dict(r) for r in rows]

    def complete_run(self, run_id: str, status: str,
                     aggregate: dict[str, Any]) -> None:
        self._db.execute(text(
            "UPDATE eval_runs SET status = :st, aggregate = CAST(:agg AS JSONB),"
            " finished_at = now(), updated_at = now() WHERE id = :id"),
            {"st": status, "agg": json.dumps(aggregate, default=str),
             "id": run_id})
        self._db.commit()

    def record_score(self, score: dict[str, Any]) -> None:
        """Sink per-case judgments to EXISTS Score when refs exist (subject
        required there); the run aggregate always embeds cases regardless."""
        from tollms.models.scores import Score

        trace_id = score.get("trace_id")
        prompt_log_id = _as_uuid(score.get("prompt_log_id"))
        if trace_id is None and prompt_log_id is None:
            return  # ref-less case: aggregate embed is the record
        run = self._db.execute(text(
            "SELECT r.dataset_id, d.owner_user_id, d.owner_org_id "
            "FROM eval_runs r JOIN eval_datasets d ON d.id = r.dataset_id "
            "WHERE r.id = :id"), {"id": score.get("run_id")}).mappings().first()
        if run is None:
            return
        today = datetime.now(timezone.utc).date()
        self._db.add(Score(
            user_id=run["owner_user_id"], org_id=run["owner_org_id"],
            name="eval.case", subject_day=today, data_type="numeric",
            value_num=Decimal(str(score.get("score", 0.0))),
            trace_id=trace_id, prompt_log_id=prompt_log_id,
            experiment_id=str(score.get("run_id")), source="system",
            comment=str(score.get("item_id") or "")[:1024]))
        try:
            self._db.commit()
        except Exception:  # rewrite-UQ race: latest wins, never fail the run
            self._db.rollback()
            logger.debug("eval score rewrite collision ignored")


def _as_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (ValueError, TypeError):
        return None
