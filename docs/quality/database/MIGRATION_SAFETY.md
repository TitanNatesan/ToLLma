# Migration Safety Policy (DB-04 gate + DB-06 + DB-07)

Source: DB-04 evidence gate (read-only review of all 16 revisions, 2026-11-30).
Standing rule: **no forward destructive migration runs without row-count + backup/export + rollback-limits evidence.**

## DB-06 — Irreversible migrations (documented, recovery procedures)

| Migration | Irreversible aspect | Recovery |
|---|---|---|
| `agents_p5_models.py` downgrade | Drops 16 tables incl. `secrets`, `secret_versions`, audit, agents/runs | Full DB backup + secrets re-enrollment; never downgrade without backup |
| `kb_phase4_tables.py` downgrade | Drops `kb_ingest_jobs/chunks/documents`, `knowledge_bases` (user KB) | Export KB (storage_uri blobs + DB rows) before any downgrade |
| `memory_p6_models.py` downgrade | Drops `memory_facts` (vault ciphertext, unrecoverable), traces/spans, eval data | Backup first; ciphertext unrecoverable without it |
| `prompts_embd15_phase3.py` downgrade | Drops prompt library (7 tables) + embedding registry | Export library before downgrade |
| `routing_rel13_key_routing_budgets.py` downgrade | Drops `budget_holds/pools` (money), ledger, routing | Ledger export + holds-settlement precondition; money state must reconcile first |
| `229b12f96076` base downgrade | Drops all core tables + 7 ENUM types | Full DB backup; never exercise forward of base |
| `c41d7e2a9b03` downgrade | No-op (PG cannot drop enum label) + manual data step; old code fails on `SUMMARY` rows — forward-only in practice | Follow `c41d7e2a9b03:11-20` data step (`DELETE ... WHERE role='SUMMARY'` vs `UPDATE ... SET role='SYSTEM'`) |
| `325e07fea96b` downgrade | Restores global UQ, drops `kb_id` scope; cross-scope reuse fails loudly | Pre-downgrade query `GROUP BY idempotency_key HAVING COUNT(DISTINCT kb_id)>1`; re-scope script required if non-empty |
| `38aa765cebc8` downgrade | Tree structure (`parent/version/active_leaf` + constraints/indexes) unrecoverable; row data preserved | Full DB backup first (structure unrecoverable without it) |
| `c986cb801cce` downgrade | Drops 4 capability flags; manual `supports_*` overrides discarded (re-derivable part backfills, overrides do not) | Export overrides first |
| `embd_owner_scope` downgrade | Drops BYOK ownership attribution + vault linkage | Export attribution first |
| `1cc5e1d21232` (`outbox_events`) downgrade | Unstaged events lost | Drain precondition: `published_at IS NULL` must be 0 |
| `sec04_credential_kek` downgrade | Drops kid bookkeeping columns only; blobs stay decryptable as legacy v1 | Re-upgrade re-backfills `v1`; post-rotation `kid` annotations unrecoverable — re-annotate |
| `db03` downgrade | Drops `ix_budget_holds_run_id` + FK (additive objects only) | No data path needed |
| `db05` downgrade | Drops `uq_budget_holds_request_id` + `request_id` column (additive objects only) | No data path needed |
| `db02_db11` downgrade | Drops 15 FK indexes (additive objects only) | No data path needed |
| `memory_p6b_widen_checks` downgrade | Restores narrow CHECKs; fails closed on new-vocab rows (safe abort, no touch) | Reconcile new-vocab rows first |
| `07b886a5c52f` downgrade | Order-correct; scope limits per module docstring | Follow module docstring scope limits |

## DB-07

## DB-07 — Heavy-migration policy (future production-scale changes)

1. `CREATE INDEX CONCURRENTLY` for concurrent indexes — requires running outside `env.py`'s `begin_transaction()` (separate migration with autocommit or offline step); current plain-`CREATE INDEX` pattern is correct only for small/empty tables.
2. `ALTER ... ADD CONSTRAINT ... NOT VALID` + separate `VALIDATE CONSTRAINT` for CHECK/FK validation on large tables (already the pattern for `budget_holds.run_id`).
3. Batched backfills (`UPDATE ... WHERE id IN (SELECT ... LIMIT n)`) for multi-row data migrations; never full-table rewrite in one statement on `messages`/`spans`/`traces`/`eval_runs`.
4. Measure lock duration: `statement_timeout` + off-peak scheduling for any `ACCESS EXCLUSIVE` on hot tables.
5. Do not add complexity to small migrations without justification (current plain pattern stays for dimension tables).

## Lock-risk inventory (known, from gate review)

- `38aa765cebc8`: 3 full-table UPDATEs + NOT NULL + 4 non-concurrent indexes on `messages`/`conversations`.
- `memory_p6b_widen_checks` + `07b886a5c52f`: CHECK add/drop validates every row (`eval_runs/spans/traces` unbounded) — use NOT VALID + VALIDATE at scale.
- `325e07fea96b`: UPDATE + DELETE + NOT NULL + UQ swap + index on `kb_ingest_jobs` (medium-high on busy ingest).

## DB-04 — Forward destructive-migration rule (standing gate)

No forward migration ships a silent destructive statement. Every `DELETE`/`DROP`/lossy `UPDATE` in an
upgrade path must carry, in the revision docstring: (1) orphan-only or row-count guard (`SELECT COUNT(*)`
precondition, logged), (2) backup/export step naming the recovery path, (3) why the loss is acceptable.
Applied migrations are history: never edit their DDL after a shared DB has run them — correct the
docstring only (as done for `c986cb801cce:25-29`, `memory_p6b:15-18`, `db02_db11:21-23`), and put any
behavior change in a new revision. Downgrade data-loss limits from gate review: `agents_p5` (16 tables
incl. secrets, no re-upload path), `memory_p6` (vault ciphertext unrecoverable), `c986` capability-flag
overrides (re-derivable part backfills, manual overrides do not), `325e` `kb_id` scope, outbox
`1cc5e1d21232` (unstaged events), BYOK columns (`embd_owner_scope`), capability flags (`c986:108-110`),
worker retry state (`262c5b5bc23a`). Downgrade preconditions live in the DB-06 table above; running any
of them without its backup/export step is a gate violation.
