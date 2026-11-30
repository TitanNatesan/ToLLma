"""Phase 6b: widen P6 CHECKs to the engine vocabularies (6.4/6.7).

Revision ID: memory_p6b_widen_checks
Revises: memory_p6

- ``ck_eval_runs_target_type``: 3 legacy types -> all 9 TARGET_TYPES in
  ``services/evals/metrics.py``.
- ``ck_eval_runs_status``: + ``partial`` (engine terminal status).
- ``ck_spans_kind``: 9 ERD kinds -> all 13 SPAN_KINDS in
  ``services/tracing/recorder.py`` (stored verbatim, no mapping).
- Orphan guard: delete ``memory_fact_embeddings`` rows whose ``fact_id``
  has no ``memory_facts`` parent, then ensure the P6 FK exists (no-op
  when ``memory_p6`` already created it).

Downgrade restores the three narrow CHECKs and fails loudly when wide rows
exist (delete/re-scope them first — the CHECK violation names the rows).
No data rewrite: PostgreSQL validates existing rows against the restored
CHECK and aborts (no rows touched) while wide rows exist.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'memory_p6b_widen_checks'
down_revision: str | None = 'memory_p6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TARGET = (
    "target_type IN ('prompt_version', 'agent_version', 'retrieval_config')")
_NEW_TARGET = (
    "target_type IN ('prompt_version', 'agent_version', 'retrieval_config', "
    "'model_behavior', 'tool_execution', 'ocr_quality', "
    "'retrieval_quality', 'embedding_quality', 'guardrail')")
_OLD_STATUS = "status IN ('queued', 'running', 'succeeded', 'failed')"
_NEW_STATUS = (
    "status IN ('queued', 'running', 'succeeded', 'failed', 'partial')")
_OLD_KIND = (
    "kind IN ('gateway', 'guardrail', 'routing', 'model', "
    "'retrieval', 'embedding', 'tool', 'agent_step', 'memory')")
_NEW_KIND = (
    "kind IN ('request', 'agent', 'step', 'model', 'tool', 'ocr', "
    "'embedding', 'retrieval', 'guardrail', 'usage', 'cost', "
    "'latency', 'error')")


def upgrade() -> None:
    # Orphan sweep first: no FK add may run against dangling rows.
    op.execute(sa.text(
        "DELETE FROM memory_fact_embeddings m "
        "WHERE NOT EXISTS (SELECT 1 FROM memory_facts f "
        "WHERE f.id = m.fact_id)"))
    # memory_p6 already created this FK on a clean DB — only fill the gap
    # when it is missing (e.g. pre-P6 orphan blocked the original ADD).
    op.execute(sa.text(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
        "WHERE conname = 'fk_memory_fact_embeddings_fact') THEN "
        "ALTER TABLE memory_fact_embeddings ADD CONSTRAINT "
        "fk_memory_fact_embeddings_fact FOREIGN KEY (fact_id) "
        "REFERENCES memory_facts(id) ON DELETE CASCADE; "
        "END IF; END $$"))
    for table, name, using in (
        ("eval_runs", "ck_eval_runs_target_type", _NEW_TARGET),
        ("eval_runs", "ck_eval_runs_status", _NEW_STATUS),
        ("spans", "ck_spans_kind", _NEW_KIND),
    ):
        op.execute(sa.text(
            f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}"))
        op.execute(sa.text(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({using})"))


def downgrade() -> None:
    for table, name, using in (
        ("spans", "ck_spans_kind", _OLD_KIND),
        ("eval_runs", "ck_eval_runs_status", _OLD_STATUS),
        ("eval_runs", "ck_eval_runs_target_type", _OLD_TARGET),
    ):
        op.execute(sa.text(
            f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}"))
        op.execute(sa.text(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({using})"))
