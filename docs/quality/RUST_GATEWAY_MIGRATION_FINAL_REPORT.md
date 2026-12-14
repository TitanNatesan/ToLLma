# Rust Gateway Migration — Cutover Readiness Assessment (W5-01)

> **Status: NOT READY for cutover. No prod target exists; no prod traffic; no traffic switch authorized.**
> **Gates 1/2/3/5/6 OPEN per `docs/quality/CUTOVER_CHECKLIST.md:22-30`. Legacy stays serving (W5-04 KEEP).**
> **This report makes no prod-readiness, canary, or 7-day-stability claim. Do NOT stage.**

Date: 2026-12-13. Scope: readiness assessment only — no code, no infra, no traffic change.
Baseline: branch `rust-dev`, SHA `e14f52a9ff971cecd66f5387ab6c87cf637cf9e7` (tracker `:3-4`).
Basis (read in full before writing): tracker (41 rows, `RUST_GATEWAY_MIGRATION_COMPLETION_TRACKER.md`),
`ROLLBACK_RUNBOOK.md`, `RUST_GATEWAY_MIGRATION_EVIDENCE.md`, `W4_05_ACCOUNTING_EVIDENCE.md`,
`RUST_GATEWAY_LEGACY_INVENTORY.md`, `LOCAL_CANARY_BOUNDS.md`, plus the Wave-0 audit
(`RUST_GATEWAY_MIGRATION_AUDIT.md`), `CUTOVER_CHECKLIST.md`, `DIFFERENTIAL_ROLLBACK_HARNESS.md`.

## 1. Contract completeness

- **24 schemas.** `docs/migration/contracts/` holds 24 `*.schema.json` files (18 baseline + 6 Wave-0
  additions: `model_entry_post`, `probe`, `spend_snapshot`, `credential_mint`, `credential_redeem`,
  `credential_resolve`); reconciled in audit `:10-12` and tracker W0-07 (`:23`).
- **25 FIXMAP.** FIXMAP grew 11 → 13 (W0-07, mapping two 2026-12-08 fixtures) → 20 (W1-12 expires_at,
  `differential.rs` + harness) → **20 → 25** with 6 generation-lifecycle fixtures in W3-07 (`:63`).
- **Generation deltas.** W3-02..W3-06 (`:58-62`) applied additive B1/B2/B3/B4/M1/M2/M3 amendments to
  `generation_lifecycle.schema.json`; review APPROVE + QA PASS each, "proposal-pin holds".
- **Harness 23/23.** W3-07 contract-test suite PASS 23/23 (`:63`); W0-07/W1-12 harness runs 9/0 and
  10/10 → 17/17 confirm-APPROVE (`:40`, `:17-23`).
- Residual (audit `:33-49`): `provider-entry` and `summarize` remain the only internal seams without a
  schema; `generation_lifecycle` stays proposal-only (§18/ADR-12); a few stale doc refs recorded as
  owning-lane debt. None blocks the freeze; none authorizes cutover.

## 2. Differential parity

- **Rust 266/0.** W2-04 Rust lifecycle suite re-review APPROVE + QA PASS **266/0** (`:49`); supporting
  suite counts along the way: 241/0 (W1-01..W1-05), 240/0 (W1-06/07), 249/0 (W1-11, W2-01), 252/0 (W2-06).
- **Differential 17/17.** W1-12 differential confirm-APPROVE **17/17** with gate line 249/23/0/0 (`:40`).
- **Byte-vectors.** SSE byte-identity green via `sse_bytes.rs` + `sse_formats.rs` + `vectors/sse_{frames,formats}.json`
  (W1-10, `:38`; cutover checklist `:10-11`).
- **24-vector oracle 0-diffs.** Costing oracle 24 × 0-diff + differential 10/10 (W1-09, `:37`); Python↔Rust
  spend VERIFIED equal via micros-ceiling + oracle cross-check (`CUTOVER_CHECKLIST.md:17`).
- **UTF-8 delta recorded.** W1-10 scope explicitly "(UTF-8 delta recorded)" (`:38`); sse/translate re-QA
  adjudicated ARTIFACT + suite 241/0 byte-vectors green.
- Read-only live shadow (W4-01/02): 3/3 codes+words-only PASS on fresh image `5ca698de` (2026-12-13),
  with the REQUIRED caveat that codes+words ≠ semantic readiness equivalence
  (`RUST_GATEWAY_MIGRATION_EVIDENCE.md:34-43`). Gate-3-OPEN caveat carried.

## 3. Money-path correctness

- **Hold ports inert + mapped.** W2-01/W2-02/W2-03 (`:46-48`): Rust `live.rs` + `providers.rs` ports only,
  Python `budgets/internal.py` server-only, no logic duplication; security APPROVE + QA PASS 249/0;
  verdicts inert/deny-safe, replay-honest, 404/422 preserved, full-release-only. Scope-confinement note
  recorded for wiring.
- **Credential server verified-no-diff.** W2-05 (`:50`): security APPROVE + QA PASS (62/3 isolated DB,
  6/6 negative paths green), **zero src+apps diff, zero test mods** — the server needed no change.
- **Invoke secrecy.** W2-06 (`:51`): `upstream.rs` security APPROVE + QA PASS 252/0, 3/3 named; airtight
  secrecy, no bypass, safe mapping; 2 pre-existing-surface minors noted.
- **Lifecycle e2e 14+9.** W2-04 (`:49`): `rust/gateway/tests/hold_lifecycle.rs` (**14 tests**) +
  `backend/tests/s1_verify_money/test_money_holds_http.py` (**9 tests**); Rust re-review APPROVE + QA
  PASS 266/0; Python re-review APPROVE + PASS 9/9 (36/36).
- **Relay at-least-once wording.** `W4_05_ACCOUNTING_EVIDENCE.md:140-154` (reviewer-mandated): money-event
  append exactly-once on `(request_id,type)`; relay publish-then-mark **at-least-once**
  (`relay.py:104-107` XADD-before-commit); consumer dedupe via `(request_id,event_id)`; **no consumer
  exists yet so end-to-end dedupe unproven** — no stronger delivery claim is made.

## 4. Credential handling

- **GETDEL atomic.** Single-use credref pop is `GETDEL`; batched reconciliation equals the per-key path
  (`DIFFERENTIAL_ROLLBACK_HARNESS.md:109-113`).
- **Burn-on-mismatch.** Mismatch burns the ref (no retry with the same ref); reversion bases in
  `ROLLBACK_RUNBOOK.md:151-153` (≤60s TTL drain-waits are TTL *inference* — the 60s wait was never executed).
- **Secret boundary.** Local `.env` holds dev-grade secrets only (`local-dev-*`); no prod secrets, no prod
  KEK rotation (`LOCAL_CANARY_BOUNDS.md:41-43`; `CUTOVER_CHECKLIST.md:32` non-authorizations).
- **Any-holder-mint deferred to CUTOVER mTLS.** Open follow-up from W0-06 (`:22`, "any-holder-mint authz → W2");
  residual posture: any-holder-mint risk is accepted only behind future CUTOVER mTLS — see §9. No prod
  credential path is exercised anywhere in this mission (W4_05 §5 secrets note, `:156-160`).

## 5. Generation lifecycle

- **Rust stateless / null-ids.** W3-04 (`:60`): Rust upstream cancel is a stateless drop; blank-id guards
  in `live.rs` (W1-04/W1-05, `:32-33`).
- **Python authoritative.** Backend generation driver + scheduler sweep own lifecycle state; sweep marks
  `QUEUED`/`RUNNING` → `FAILED` (`backend/apps/gateway_app/main.py:58-80`, cited in runbook `:125`).
- **§18 still PROPOSAL for the split.** Audit `:42` and W3-02..W3-06 verdicts (`:58-62`): schema deltas are
  additive and the **proposal-pin holds** — the Rust/Python ownership split is specified, not promoted.
  Lifecycle fixtures (adopt-409, terminal-FAILED, cancel-partial, reattach-snapshot, sweep-FAILED) frozen
  in W3-07 with 2 realism minors as follow-up.
- **Sweep proof-of-life is liveness-only.** The sweep log line (`budgets: reconciler expired 1 stale holds`)
  proves the reconciler ran and retired one stale row — NOT settlement proof; it proves nothing about money
  movement, Valkey settlement, or ledger correctness (`W4_05_ACCOUNTING_EVIDENCE.md:131-134`).

## 6. Observability / health

- **Per-side health semantics (differ by design).**
  - Legacy `:8101`: Postgres reachability + alembic-head match (`expected == live == db12_index_debt_close`),
    503-on-mismatch (`RUST_GATEWAY_MIGRATION_EVIDENCE.md:28,38-39`; runbook `:19`).
  - Rust `:8103`: Valkey (when enabled) + downstream reachability where reachable = any-Ok incl. 404
    (`routes.rs:206-214`); `service_identity gateway/0.1.0` via `GET /health/live`, a Rust-only route
    (harness `:40-42`).
  - `/health/cache`: Python rich metrics (hit-rate/keys/server) vs Rust reachable/degraded-only — same
    `healthy` word, different richness (harness `:72-74`).
- **Gate-3-OPEN.** Readiness-gate definition is MISSING; the joint readiness gate is OPEN
  (`CUTOVER_CHECKLIST.md:22-30` items 3–4); differential PASS lines compare codes + status words only and
  do NOT establish semantic readiness equivalence (evidence `:34-43`; harness `:31-38`).

## 7. Rollback

- **Stop-one-container procedure.** `docker compose --profile rust-gateway stop gateway-rs` (profile flag
  required), then post-stop single-edge check — **do NOT use `diff_edges.sh`** post-stop (refused `:8103`
  is the expected state, and the script exits 1 on refused). Full procedure: `ROLLBACK_RUNBOOK.md:38-86`.
- **Reversion bases (proven, read-only).** Bare-up profile gating (11 vs 12 services); legacy `:8101`
  health+ready 200 with migration match; concurrent 200s prove **port separation only, NOT state isolation**
  (shared Postgres volume via HTTP seams + shared Valkey; shadow writes mutate shared ledger even with test
  identities — runbook `:89-104`); `depends_on` chains; `gateway-rs` declares no volumes and has no direct
  PG connection (no orphaned volume / no DDL — runbook `:145-154`).
- **Gate 2 OPEN pending timed drill.** Reversion + timing **never executed**: stop, post-stop checks, `ps`
  scope, timed drain, 60s credref wait, in-flight kill test all DEFERRED (runbook `:23-32,158-169`);
  gate 2 OPEN per `CUTOVER_CHECKLIST.md:25` and `DIFFERENTIAL_ROLLBACK_HARNESS.md:78`. Guard-order oracle
  split documented for post-rollback verification (expect `:8101` 404-oracle, not `:8103` 403 — runbook
  `:134-143`); fail-open conditioner and drop≠drain semantics apply (runbook `:108-130`).

## 8. Performance

- **No load/latency harness ran. No numbers are claimed.** `CUTOVER_CHECKLIST.md:29` gate 5: "no
  Rust-vs-Python load/latency comparison exists — Status: MISSING". `RUST_GATEWAY_MIGRATION_EVIDENCE.md:52-57`
  confirms: no traffic shifting, no load/latency run, no failure-injection, no timing measurement.
- **Only measured counts cited:** unit/integration pass counts in §§1–3 above (e.g. 266/0, 17/17, 23/23,
  249/0, 252/0, 9/9, 36/36, 62/3-isolated) and 3/3 loopback codes+words PASS. Throughput, p50/p99, and
  error-budget figures do not exist and are not inferred.

## 9. Security

- **Review outcomes per wave** (tracker `Reviewer`/`Status` columns): W0-01..W0-07 review APPROVE + QA PASS
  (`:17-23`); W1-01..W1-12 review APPROVE incl. re-reviews with zero-findings confirm-APPROVE (`:29-40`);
  W2-01..W2-06 security APPROVE + QA PASS incl. W2-05 verified-no-diff (`:46-51`); W3-02..W3-07 review
  APPROVE + QA PASS (`:58-63`); W4-01..W4-05 review APPROVE + QA PASS, W4-04 VERIFIED-PARTIAL (`:69-73`).
- **Residual notes (all open, none blocking local shadow; all blocking cutover):**
  1. **Any-holder-mint** — authorization gap deferred to CUTOVER mTLS (§4 above; W0-06 follow-up, `:22`).
  2. **Fail-open-on-Valkey-outage conditioner** — both sides fail open on Valkey outage
     (`backend/src/tollms/services/reliability/idempotency.py:139-148`; `rust/gateway/src/idempotency.rs:230`);
     during outage duplicates execute and the duplicate→409/no-second-charge guarantee does not hold —
     every idempotency citation MUST carry the conditioner (runbook `:108-118`).
  3. **Sweep TTL-heal** — cancel path does not call `record_usage`; reservation heals by TTL
     (`executor.py:417 ctx=None`; `holds.py:213-219`); `reconcile_chat_usage` silently no-ops when ctx or
     request_id is None (`key_policy.py:362-363`) — reviewer-mandated sentences in W4_05 §3 (`:136-138`).
  4. No prod secrets boundary beyond local dev-grade secrets; no consumer for relay dedupe (§§3–4).

## 10. Documentation index

| Artifact | Path |
|---|---|
| Contract schemas (24) + fixtures | `docs/migration/contracts/*.schema.json`, `docs/migration/contracts/fixtures/` |
| Contract API reference | `docs/migration/contracts/API_CONTRACTS.md` |
| Wave-0 freeze audit | `docs/quality/RUST_GATEWAY_MIGRATION_AUDIT.md` |
| Completion tracker (41 rows) | `docs/quality/RUST_GATEWAY_MIGRATION_COMPLETION_TRACKER.md` |
| Differential evidence (W4-01/02) | `docs/quality/RUST_GATEWAY_MIGRATION_EVIDENCE.md` |
| Differential / rollback harness | `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` |
| Rollback runbook (W4-04) | `docs/quality/ROLLBACK_RUNBOOK.md` |
| Local canary bounds (W4-03) | `docs/quality/LOCAL_CANARY_BOUNDS.md` |
| Accounting + executor evidence (W4-05) | `docs/quality/W4_05_ACCOUNTING_EVIDENCE.md` |
| Legacy inventory + KEEP decision (W5-03/04) | `docs/quality/RUST_GATEWAY_LEGACY_INVENTORY.md` |
| Cutover gates (all open) | `docs/quality/CUTOVER_CHECKLIST.md` |
| This assessment (W5-01) | `docs/quality/RUST_GATEWAY_MIGRATION_FINAL_REPORT.md` |

## VERDICT: NOT READY for cutover

1. **No prod target.** No prod environment, no prod traffic, no prod DNS/LB, no prod secrets
   (`LOCAL_CANARY_BOUNDS.md:31-48`; tracker `:5`). There is nothing to cut over to.
2. **Gates 1/2/3/5/6 open** (`CUTOVER_CHECKLIST.md:22-30`): (1) failure-injection at cutover topology —
   MISSING; (2) rollback rehearsal with timing — NOT performed; (3) readiness-gate definition + signed
   evidence — MISSING; (5) load/latency harness — MISSING; (6) relay + HTTP redeem deployment — STAGED,
   not deployed. (Gate 4, checklist-doc execution, requires 1–3 + 5 green + owner sign-off — NOT EXECUTED.)
3. **Legacy stays serving (W5-04 KEEP).** Legacy Python gateway remains the live local edge `:8101`; Rust
   stays profile-gated shadow `:8103`; removal breaks dev/tests/rollback (tracker `:82`; inventory W5-03).
4. No canary was performed and none is claimed (`LOCAL_CANARY_BOUNDS.md:5-8`); no 7-day stability window
   exists or is asserted anywhere in the evidence chain.

**Next to close (owner-scheduled, none authorized here):** gates 1, 2 (timed drill), 3, 5, 6 + owner
sign-off, then a separately authorized cutover decision. Until then: shadow-only, legacy-serving.
