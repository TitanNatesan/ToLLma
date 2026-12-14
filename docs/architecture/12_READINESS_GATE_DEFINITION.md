# 12 — Readiness Gate Definition (CUTOVER GATE 3)

> **Status: PROPOSAL — NOT RATIFIED. No owner sign-off. Cutover is NOT authorized.**
> Reference: `docs/quality/CUTOVER_CHECKLIST.md:23-29` (gate 3 MISSING until this document is signed).
> Evidence basis below is transcribed from existing code/docs; no new measurements were taken for this proposal.
>
> **Ground truth 2026-12-14 — still PROPOSAL.** Local verification is green:
> backend 2945/0 over 3 consecutive full runs, Rust 291/0, frontend 724/0,
> soak started 2026-12-14T03:45Z. The local edge is Rust `:8101` with
> gateway-python-legacy `:8103` as fallback. That is LOCAL standing only: no
> prod target, prod secrets, prod routing, or prod observability sink exists,
> so every prod gate below is UNTESTED. Local green is not gate approval; no
> owner sign-off exists and cutover remains NOT authorized.

## 1. Scope

This gate defines the probe set and pass thresholds that must ALL be green
immediately pre-flip, the failure-injection and load evidence required, and the
rollback triggers. It covers the local cutover topology only
(`gateway` (Rust edge, ex-`gateway-rs`) + `gateway-python-legacy` + `platform-workspace` +
`provider-runtime` + Postgres + Valkey + `embd` + `ocr` + Qdrant/TEI).

Non-goals: prod target, prod secrets, prod routing, prod observability sink —
all REQUIRED-ABSENT per `docs/quality/ROLLBACK_RUNBOOK.md` §Deployment.

## 2. Probe set (all required pre-flip)

| # | Probe | Expected | Source |
|---|---|---|---|
| R1 | Rust `GET /health/live` | `200` once serving (never gates) | `rust/gateway/src/main.rs:30-31`; `rust/gateway/src/routes.rs:3493-3494` |
| R2 | Rust `GET /health/ready` | `200` + `status: ok`; `503` unless Valkey (when enabled) + invoke + broker + catalog ALL reachable; 2s per-dependency probe timeout, joined not sequenced | `rust/gateway/src/routes.rs:283-323`, probe client `:257-271` (2s) |
| R3 | Rust boot gate | Refuse-to-bind (non-zero exit) when any required downstream unreachable at boot: Valkey PING (2s-bounded) + one GET per invoke/broker/catalog base URL (2s each, joined; worst case ~4s); disabled cache excuses Valkey only | `rust/gateway/src/main.rs:12-18,42-44,172-206`, decision table `:257-272` |
| P1 | Platform `GET /health/ready` | `200` + `status: ok` + `database: reachable` + migration `expected == live` (single head computed by `_expected_heads()`; live from `alembic_version`) | `backend/src/tollms/api/health/router.py:65-110`, heads `:33-57` |
| P2 | Platform `GET /health` (liveness) | `200` `{"status": "ok"}` | `router.py:60-62` |
| G1 | Legacy gateway `:8103 /health` + `/health/ready` | Both `200`; ready body migration `expected == live` | Runbook §2a/§2c; rehearsal §8 |
| T1 | Runtime `GET /health/live` | `200` `status: ok` | `backend/apps/runtime_app/main.py:71-73` |
| T2 | Runtime `GET /health/ready` | `200` `status: ok`; `valkey: reachable\|bypass` (best-effort, never 503s on Valkey) | `runtime_app/main.py:75-84` |
| V1 | Valkey PING | `reachable` from Rust (`/health/ready` + `/health/cache`), Python (`/health/cache`), and runtime (`ready`); outage conditioner applies (§5) | `routes.rs:250-255`, `health/router.py:113-138`, `runtime_app/main.py:79` |
| D1 | Postgres ready | `pg_isready` healthy (compose `postgres` healthcheck, 3s interval, 5 retries) AND platform `/health/ready` `200` with `expected == live` | `docker-compose.yml` `postgres` block; `router.py:73-110` |
| S1 | embd `GET /ready` | `200` (no inference; readiness probe only) | `docker-compose.yml:351-358`; `PERFORMANCE_BASELINE.md:122` (PT-01 §B.3) |
| S2 | ocr `GET /ready` | `200` (no inference; readiness probe only) | `docker-compose.yml:418-431`; `PERFORMANCE_BASELINE.md:124` (PT-01 §B.3) |
| S3 | Qdrant/TEI | Reachable per compose health gating; sidecar probes do no inference (PT-01 §B.3) | `PERFORMANCE_BASELINE.md:126`; compose healthcheck blocks |

Reachability definition (Rust): ANY HTTP response (even 4xx/5xx) counts as
reachable; only transport failure counts as unreachable (`routes.rs:273-281`,
`main.rs:62-68`).

## 3. Pass thresholds (ALL must hold pre-flip)

1. **All probes §2 return 200/healthy.** Any `503`/`degraded`/`unreachable`
   (except runtime `valkey: bypass` and `catalog_seeded: false` on fresh dev)
   = NO-GO.
2. **Migration match:** platform `/health/ready` body `expected == live`
   (single head; mismatch = NO-GO). Rehearsal-observed head was
   `db12_index_debt_close` (evidence only, now superseded; live head
   `sec05_kek_status_index` per `backend/alembic/versions/sec05_kek_status_index.py:18-19`).
3. **Boot gate:** `gateway` (ex-`gateway-rs`) starts clean (no
   `readiness gate failed` bail). A boot refusal = NO-GO (never bypass by
   disabling checks).
4. **Rehearsal timing bounds** (shadow-era timed drill, `ROLLBACK_RUNBOOK.md`
   Appendix R — the only executed timings; full cutover rehearsal DEFERRED).
   The drill was recorded 2026-12-12/13 when the Rust edge was the opt-in
   shadow on `:8103` and legacy held `:8101`; the service is now `gateway` on
   `:8101` with legacy fallback on `:8103`, so the port labels in these
   recorded results are historical, not current topology:
   - `build gateway-rs` (cached): ~`2s`.
   - `stop gateway-rs`: ~`0s`; post-stop `:8103` refused (curl exit 7,
     expected), `:8101` + `:8000` stay `200`.
   - `start gateway-rs`: `:8103` live+ready `200` within ~`3s`
     (includes intentional 3s sleep before check).
   - Containers outside the stop/start scope untouched: legacy + platform
     `StartedAt` identical before/after.
   - Bound: any stop/start exceeding `30s` `stop_grace_period`, any legacy
     `:8101` non-200 during the window, or any out-of-scope restart = NO-GO.
   - Probe/drain budgets: Rust per-dependency probe `2s`
     (`main.rs:44`, `routes.rs:266`); drain `25s` < compose
     `stop_grace_period` `30s` (`main.rs:47`, test
     `drain_budget_fits_compose_stop_grace_period`).
5. **Valkey 60s drain inference (NOT proven):** credref keys carry ≤60s TTL +
   `GETDEL` consumption; the 60s drain wait was NEVER executed — state as
   inference, never as observed (Runbook §7). Pre-flip must still wait the
   60s after Valkey-affecting changes; skipping the wait = NO-GO.

## 4. Failure-injection list (required evidence, cutover topology)

Run against the **Rust edge** (not just Python) with provider fakes; record
exit codes + counts. Baseline shapes from `test_failover_polarity.py:1-17`
(DUP-02 owner-approved fail-closed policy):

1. PG spend snapshot down → deny, never `Decimal(0)`-allow; no Valkey
   reservation after deny (`key_policy.py:140,162,211`).
2. Billing ledger failure on success → `503 DATABASE_ERROR` + 0/0 refund +
   idem-fail, never success-with-warning (`service.py:379,1282,1406,1637`).
3. Snapshot/ledger outage → fail-closed (Rust already fail-closed; Python
   enforced to match; 6/6 green in Python — must re-prove at Rust edge).
4. Valkey outage → idempotency fail-OPEN on BOTH sides (duplicates EXECUTE):
   `idempotency.py:139-148`, `rust/.../idempotency.rs:230`. No
   "duplicate → 409/no-charge" claim holds during outage (§5 conditioner).
5. Guardrail conditional: block-policy fail-closed / allow-policy fail-open
   (unchanged) — prove at Rust edge via `guardrail-eval` seam
   (`policies()=vec![]` staged gap noted in cutover gate 6).
6. Promptlog fail-open; Valkey reservation fail-open — prove no request
   denial on these two outages alone.
7. In-flight kill during `stop gateway` (ex-`gateway-rs`): original may time out while its
   legacy row sweeps `QUEUED/RUNNING → FAILED` (`gateway_app/main.py:58-80`);
   same-key retry → `422` failed-claim (expected, not corruption); duplicates
   → `409`/Wait only when Valkey healthy (Runbook §4-§5).
8. Oracle split (not a regression): guard denial at `:8101` (Rust edge) → `403`
   (key-policy `routes.rs:502-515`, enforced `:596-606`; allow-list
   `:645`; guardrail pre `:835-863`, bridge-fail-closed `:899,917`,
   local `:973`); in-app `:8103` (Python fallback) path → `404` oracle
   (`key_policy.py:309-314`).

Pass bar: every scenario denies/allows per the polarity above with zero
inversions; any inversion = NO-GO.

## 5. Standing conditioners (cite on every verdict)

- **Valkey-healthy conditioner:** no-double-accounting holds ONLY when Valkey
  is healthy. Every idempotency citation MUST carry:
  *"provided Valkey healthy; during Valkey outage duplicates execute."*
- **Port-separation ≠ state-isolation:** concurrent `:8101` + `:8103` 200s
  prove TCP separation only. Shared PG volume + shared Valkey keyspace +
  edge writes mutate shared state (test identities scope rows, not
  isolation) — Runbook §3.
- **Drop ≠ drain:** `stop gateway` drops in-flight Rust-edge requests; the
  25s drain budget bounds only post-signal shutdown, never the stop path.

## 6. Load/latency harness criteria (PROPOSED — no Rust-vs-Python comparison exists)

Required before any cutover vote (`CUTOVER_CHECKLIST.md:29`,
`PERFORMANCE_COMPARISON_REPORT.md:28,31`). Baselines quoted from
`docs/quality/performance/` (PT-01/PT-02) as the floor to beat, not as pass
evidence:

- Matrix: read-only internal endpoints + Rust `GET /health` + gateway chat
  path, shared keep-alive client, 3 warm-ups excluded per series, semaphore
  `c ∈ {1,4,8}`, `n ≥ 25` per cell (`n=120` endurance; `n=50` gateway-rs
  `GET /health`; PT-02: 370 measured requests total;
  `PERFORMANCE_BASELINE.md:138-147`; endurance halves `:149`).
- Proposed pass bar (mirrors PT-02 stated gates):
  - `0` non-200, `0` timeouts, `0` 5xx at every level.
  - Worst-level `p95 ≤ 500ms` (PT-02 worst observed `150.2ms`).
  - No upward drift in endurance halves (second-half p50/p95 ≤ first-half).
  - Saturation declared where p95 grows ≥5x without throughput gain
    (`PERFORMANCE_BASELINE.md:288`; guardrail-eval 10.2x c=1→8 precedent) — saturated endpoints excluded
    from cutover or capacity-fixed first.
- Rust-vs-Python comparison (MISSING): same harness, same topology, both
  edges; publish p50/p95/error table. No traffic shift without it.

## 7. Rollback triggers (ANY ONE triggers rollback)

1. Any §2 probe non-200/degraded pre-flip or during the window (except the
   two excused §3.1 cases).
2. Migration `expected != live` at any check.
3. Error-budget breach: any 5xx/timeout in the harness window, or prod
   equivalent once a prod target exists (thresholds REQUIRED-ABSENT until
   then — Runbook §Deployment).
4. Failure-injection inversion (§4) discovered at any time.
5. Owner call — no justification required.
6. Procedure: `docker compose stop gateway` (no profile flag — the historical
   `rust-gateway` profile and `gateway-rs` service name are retired) →
   single-edge re-verify (`:8103` 200 + ready
   body match, `:8101` refused, `ps` scope `gateway exited`) — full steps
   in `ROLLBACK_RUNBOOK.md` §2b/§2c; in-flight + oracle expectations per
   Runbook §5/§6. Note: the runbook itself still uses the shadow-era names;
   this line is the current name mapping.

## 8. Sign-off

| Role | Name | Date | Verdict |
|---|---|---|---|
| Owner (cutover authority) | _SIGNER: _________________________ (leave blank — do NOT invent)_ | __________ | PROPOSAL — NOT SIGNED. Cutover NOT authorized. |

Gates 1/3/5 remain MISSING until §4 + this signature + §6 are green with
exit codes, counts, and timing evidence attached.
