# DB-08 Purge Decomposition Plan

Status: plan persisted 2026-12-11 (branch `rust-dev` @ `686603d`). This is the
standalone plan behind the DB-08 tracker one-liners
(`docs/quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md:30`,
`docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md` DB-08 row).
Requirement source: "Retention/purge job decomposed per domain"
(`docs/quality/REQUIREMENT_TRACKER.md:224`, DB-08). No code change is made by
this document; §5 is the only proposed slice.

All scheduler line numbers are from
`backend/src/tollms/services/jobs/scheduler.py` as read in-tree on 2026-12-11.

## 1. Current shape: one transaction per user

- `_purge_user_data(db, user_id)` — "Hard-delete one account's data in
  dependency order. **No commit.**" (`scheduler.py:287-288`). It issues every
  PG delete/update for one user and returns a counts dict (`:670-720`); it
  never commits or rolls back itself.
- Caller `_purge_due_accounts(db, now)` — "Per-user transaction: failure rolls
  back that user, writes a failed audit row, and continues." (`:723-725`).
  Per due user, in order:
  1. legal-hold gate — defer/skip, no audit row (`:744-746`, gate at `:801-821`);
  2. legal-acceptance carve-out — defer/skip, no audit row (`:747-764`);
  3. `counts = _purge_user_data(db, user_id)` (`:765`);
  4. per-key context invalidation (`:767-768`);
  5. session revocation via `asyncio.run(...)` (`:769`);
  6. `db.delete(user)` (`:772`) + `PurgeAuditLog(result="ok")` add (`:773-777`);
  7. `db.commit()` (`:778`) — the single commit for the whole user;
  8. **after** commit: `send_account_purged(email)` (`:779`, def
     `backend/src/tollms/services/email/service.py:229`) and
     `emit("account.purged", ..., result="ok")` (`:781`).
- Failure path: `db.rollback()` (`:783`), then a **new** transaction writes
  `PurgeAuditLog(result="failed", error=...)` and commits (`:785-794`; nested
  rollback at `:796` if even that fails), then `emit(..., result="failed")`
  (`:798`). One user's failure never blocks the next due user (loop `:741`).
- Driver `_deletion_job` (`:824-840`) runs notices then purge under the shared
  scheduler lock; scheduled daily (`JOB_DEFS`, `:999-1007`).

Consequence: steps 3–6 (including all network/filesystem I/O in §3) execute
inside the one open transaction that only commits at `:778`.

## 2. Plane order (reconstructed from `# --- X plane` comments)

Named plane comments in execution order (`rg "# --- .* plane"` = 10 hits):

| # | Plane | Comment line(s) | Deletes / does (evidence) |
|---|---|---|---|
| — | (unnamed leading section) | `:329-442` (no plane comment) | Org transfer-or-block gate `:331`; attachment paths read `:336-343`, conversations `:346-348`, stray attachments `:353-366`, attachment bytes `:367-368`; models `:370-376` before providers `:377-379`; api keys `:390` (key ids captured `:386-389`); usage aggregates anonymized `:391-395`; prompt logs `:399-401`; guardrail triggers/policies `:402-407`; prompt-logging settings/targets/overrides `:411-423`; request/api-request logs `:424-429`; export events `:430-432`; notifications `:433-435`; security-audit anonymized `:438-442` |
| 1 | agent | `:443-445` | agent runs `:446-451`, grants-to-user `:452-454`, agents `:455-457` (runs first: `agent_version_id` RESTRICT) |
| 2 | KB | `:458-461` | Qdrant point read-back `:462-471`, point drop `:472`, KB object deletes `:481-482`, KBs `:484-486` (before embedding models: RESTRICT) |
| 3 | tools | `:487-489` | invocations `:490-492`, tools `:493-495`, MCP servers `:496-498` |
| 4 | prompt | `:499-501` | prompt templates `:510-512` (versions CASCADE; count `:505-509`) |
| 5 | eval | `:513-514` | eval runs `:518-520`, eval datasets `:526-528` (items CASCADE; count `:521-525`) |
| 6 | memory | `:529-531` | fact ids `:532-539`, vector drop `:540-542`, facts `:543-548` (before embedding models: mapping RESTRICT) |
| 7 | embedding-model | `:549-550` | embedding models `:551-553` |
| 8 | secrets | `:554-556` | secret access events `:558-562`, secrets `:568-570` (versions CASCADE; count `:563-567`) |
| 9 | privacy | `:571-574` | consent `:575-577`, retention policies `:578-580`, DSR events `:582-584`, DSR requests `:585-587`, DSR attribution anonymized `:588-600` |
| 10 | org | `:601-604` | team memberships `:606-610`, membership sets `:611-615`, memberships `:616-618`, org attribution anonymized `:619-654` |
| 11 | no-code planes | `:655-665` | Comment-only: DB-enforced FK `ondelete` behaviour (CASCADE/SET NULL) verified in `models/*` — scores, shares/search index, message history, incidents/vulns/complaints/legal reporters, api-key attributions, agent approvals, secret-access actors, run pointers, prompt-version pointers, abuse-report reporter CASCADE |
| — | (tail) | `:666-669` | Valkey erasure last (`_purge_user_valkey` call `:669`), then counts return `:670-720` |

### 11-vs-15 plane-count caveat (UNVERIFIED)

- Observable in-tree: **10** named `# --- X plane` comments (`:443,458,487,499,513,529,549,554,571,601`)
  plus the no-code comment block at `:655` = **11** groupings if that block is
  counted as a plane.
- The DB-lane claim recorded in
  `docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md` (DB-08 row)
  says "15-plane order-preserving decomposition". **No in-tree mapping from
  the 10 named comments (+ no-code block) to 15 planes exists** — the extra
  four are UNVERIFIED and are not invented here. Any 15-plane enumeration
  must be produced (and cited) by whoever implements beyond §5; until then
  the citable count is 10 named + 1 no-code block, preceded by the unnamed
  leading section `:329-442`.

## 3. Network / filesystem I/O inside the transaction

All of the following run **before** the `:778` commit, i.e. inside the
per-user transaction, in call order:

| I/O | Call site | Helper (evidence) | Failure semantics today |
|---|---|---|---|
| Filesystem: attachment bytes | `scheduler.py:367-368` (`for relpath in paths: delete_bytes(relpath)`) | imported `:308` from `services.gateway.attachments` | Runs mid-transaction; a raise aborts the user purge (rollback `:783`) — proposed fix must not silently change this |
| Qdrant: KB point drops | `:472` (`_drop_qdrant_points(kb_by_collection, "kb")`) | def `:161-183`; delegates to `services.memory_expiry._drop_grouped` (`backend/src/tollms/services/memory_expiry.py:70`, via `:183`) | Best-effort: unavailable store drops 0, logs, PG stays authoritative (`:176-182`) |
| Filesystem: KB objects | `:481-482` (`_delete_kb_object(uri)` loop) | def `:186-203` ("never raises" `:187`) | Swallows + logs (`:202-203`) |
| Qdrant: memory fact points | `:540-542` (`memory_engine.drop_fact_points`) | `backend/src/tollms/services/memory_expiry.py:99` | Grouped best-effort drop (same `_drop_grouped` `:70`) |
| Valkey: purge erasure | `:669` (`_purge_user_valkey(key_ids, user_id)`), last step of `_purge_user_data` | def `:258-284` ("Never raises" `:259`) | Fail-open: logs, returns 0 (`:282-284`); comment `:666-668` states Valkey loss never fails the purge |
| Valkey: key-context invalidation | `:767-768` (per key hash, in caller) | `backend/src/tollms/services/api_keys/keys.py:154` (`cache_delete_sync`) | Inside txn, before commit |
| Valkey/session: revoke all sessions | `:769` (`asyncio.run(security.revoke_all_user_sessions(user_id))`) | `backend/src/tollms/core/sessions.py:338` | Inside txn, before commit |

Contrast (already outside the transaction): purge email `:779` and both
`emit("account.purged", ...)` `:781,:798` run after their respective commits.

## 4. Already decomposed — do-not-touch list

These jobs already delegate to single-purpose service engines; DB-08 work
must not re-inline or re-split them:

| Job (scheduler.py) | Delegates to | Evidence |
|---|---|---|
| `_budget_holds_job` `:65-85` | `services.budgets.holds.reconcile_expired` | `backend/src/tollms/services/budgets/holds.py:283` |
| `_memory_sweep_job` `:847-870` | `services.memory_expiry.sweep_expired_memory` | `backend/src/tollms/services/memory_expiry.py:23` |
| `_promptlog_cleanup_job` `:873-893` | `services.prompt_logging.retention.expire_due_logs` / `expire_zero_retention_logs` | `backend/src/tollms/services/prompt_logging/retention.py:23,53` |
| `_retention_purge_job` `:896-923` | `holds.purge_terminal`, `pools.purge_old_events`, `kb.sweeper.purge_terminal_jobs` | `holds.py:252`, `backend/src/tollms/services/budgets/pools.py:257`, `backend/src/tollms/services/kb/sweeper.py:144` |
| Qdrant grouped drops (inside purge) | `services.memory_expiry._drop_grouped` (IF-03 single impl) | `memory_expiry.py:70`; wrapper `scheduler.py:161-183` |
| Usage rollup | `services.admin.rollup.rebuild_range` | `backend/src/tollms/services/admin/rollup.py:150` (job `:46-62`) |

The account-purge body (`_purge_user_data`, `:287-720`) is the only
undecomposed unit; everything above stays as-is.

## 5. Smallest first slice (only proposed change)

**Extract the privacy plane verbatim** — `scheduler.py:571-600` (comment
`:571-574`; consent `:575-577`; retention policies `:578-580`; DSR events
`:582-584`; DSR requests `:585-587`; DSR attribution anonymization
`:588-600`) — into a named helper called from the same position in
`_purge_user_data`, preserving:

- execution order (after secrets `:554-570`, before org `:601`);
- the counts-dict keys `consent_records`, `retention_policies`,
  `dsr_requests`, `dsr_events`, `dsr_attribution_anonymized` (`:710-714`);
- no-commit semantics: the helper does not commit; the caller still commits
  once at `:778`. **Do not split commits in this slice.**
- pure-PG property: the block contains only `delete`/`update`/`select`
  against `ConsentRecord`, `RetentionPolicy`, `DSRRequest`, `DSREvent`
  (imports already at `:323`) — no filesystem, Qdrant, Valkey, or email I/O,
  so verbatim extraction cannot change I/O timing.

Gate tests (both exist in-tree):

- `backend/tests/test_purge_coverage.py`
- `backend/tests/test_account_deletion.py`

Acceptance for the slice: both suites green, counts dict byte-identical,
diff confined to `_purge_user_data` + the new helper. No other plane moves.

## 6. Open question for slice 2 (not decided here)

Post-commit I/O contract: should the §3 side effects (attachment/KB-object
filesystem deletes, Qdrant point drops, Valkey erasure + context
invalidation, session revocation) move to **after** the `:778` commit — and
if a post-commit effect then fails, is the purge reported `ok` (PG
authoritative, orphan points/bytes fail-closed at read time, as the current
best-effort comments at `:168-170` and `:666-668` already assume) or
re-queued for retry? Today the answer is mixed (best-effort helpers swallow
errors, but the transaction stays open across the I/O). This plan records
the question; it does not decide it, and no code beyond §5 is proposed.

## 7. References

- `backend/src/tollms/services/jobs/scheduler.py:287-720` — purge body;
  `:723-798` — per-user transaction caller; `:801-840` — gates/driver.
- `docs/quality/REQUIREMENT_TRACKER.md:224` — DB-08 requirement row.
- `docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md` DB-08 row —
  "15-plane" claim (§2 caveat) and slice definition provenance.
- `docs/quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md:30` — DB-08
  tracked as READY (scoping), backend batch 7.
- `docs/architecture/DATA_OWNERSHIP.md:96-102` — purge writer finding
  (36 explicit deletes in the then-current numbering; superseded by §2 here).
