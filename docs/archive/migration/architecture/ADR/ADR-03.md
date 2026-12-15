# ADR-03 — Shared Postgres, schema-per-service

Status: CONFIRMED (2026-11-25).

- Evidence: bare-UUID cross refs already the converging pattern (`kb_chunk_embeddings.chunk_id`, `BudgetHold.run_id` plain UUID `models/budgets.py:88`); ownership matrix ratified (model_repository→S4, guardrails→S4 per REQUIREMENT_TRACKER issue 3).
- Decision: one Postgres 17, schemas `gateway`/`platform`/`workspace`, per-service Alembic chains, no cross-schema FKs.
- Adjustment vs audit: none. Graduate to separate instances only on measured noisy-neighbor/compliance evidence.
