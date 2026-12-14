# ROLLBACK RUNBOOK — Local Differential Reversion (gateway-rs → legacy)

> **LOCAL-ONLY — no prod traffic, no prod target, no prod secrets. Cutover is UNAUTHORIZED.**
> **Gates 1/3/5 missing. This rehearsal is PARTIAL (read-only bases only; timed stop / re-verify NOT performed, gate 2 remains OPEN).**
> **Never label this PASS. Status: PARTIAL. CUTOVER gate 2 OPEN.**
> Reference gates: `docs/quality/CUTOVER_CHECKLIST.md:25`, `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md:78`.

Date: 2026-12-12/13 (transcribed — see §9 Evidence appendix).
Scope: local Docker stack only. Reversion direction: stop-one-container (`gateway-rs`) back to legacy-only edge.
Evidence basis: W4-04 rehearsal (bare-up invariant proven: `:8101` 200 + migration match `db12_index_debt_close`, `:8103` concurrent 200, `depends_on` chains; reversion = stop-one-container **unexecuted**), QA pending — this runbook is not QA evidence.

---

## 1. Proven vs deferred split

### PROVEN (read-only bases only)

- **Bare-up profile gating** — both config commands (see §3). Default profile hides `gateway-rs`; `--profile rust-gateway` shows it. Proven, no mutation.
- **Legacy health+ready bodies** — `:8101/health` + `:8101/ready` return 200 with migration `expected == live` (`db12_index_debt_close`). Proven.
- **Concurrent 200s (port separation only)** — `:8101` and `:8103` both 200 concurrently. This proves **port separation**, NOT state isolation (see §4).
- **`depends_on` chains** — legacy chain lighter than gateway-rs chain. Proven via config inspection (read-only).

### DEFERRED (entire reversion + timing — NOT executed)

- `docker compose --profile rust-gateway stop gateway-rs` — **never executed**.
- Post-stop single-edge check (`:8101` 200 + `:8103` refused) — **never executed**.
- Post-stop re-verify (`:8101/health` + `:8101/ready` bodies) — **never executed**.
- Post-stop `ps` scope check — **never executed**.
- Timed stop / drain timing — **NOT performed**.
- Valkey 60s credref drain wait — **never executed** (TTL inference only, see §8).
- In-flight kill test (request in flight during stop) — **never executed** (see §6).
- Gate 2 remains **OPEN** per `CUTOVER_CHECKLIST.md:25` and `DIFFERENTIAL_ROLLBACK_HARNESS.md:78`.

No reversion claim beyond the read-only bases is proven.

---

## 2. Corrected procedure (exact commands)

Do NOT use `diff_edges.sh` for the post-stop check — it exits 1 on connection-refused, which is the *expected* post-stop `:8103` state. Use the single-edge check below.

### 2a. Pre-stop baseline (read-only, proven pattern)

```bash
docker compose config --services
docker compose --profile rust-gateway config --services
docker compose --profile rust-gateway ps
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8101/health
curl -s http://127.0.0.1:8101/health/ready
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8103/health
```

Expected pre-stop: default config hides `gateway-rs` (compose profiles); `--profile` config shows it (11 vs 12 services — see §9); both edges 200.

### 2b. Reversion — prior-image revert + recreate (DEFERRED, unexecuted)

> Current-service correction (2026-12-13): service is now `gateway` on `:8101` (Rust live edge), no `--profile rust-gateway` flag (profile removed). The historical `gateway-rs` + profile command below is stale — use `docker compose stop gateway` / revert + recreate. Post-B1-deletion, valid rollback is prior-image revert + `recreate`, NOT port swap to `:8103` (`:8103` Python fallback has no chat).

```bash
docker compose stop gateway
```

Historical (stale) form: `docker compose --profile rust-gateway stop gateway-rs` — profile and service name no longer exist. Do not use.

Reference procedure: `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` §76-113.
Missing gates: `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` §115-119.

### 2c. Post-stop check (DEFERRED, unexecuted)

> Stale port-map note: pre-2026-12-13 this expected `:8101` 200 + `:8103` refused (legacy `:8101` / Rust `:8103`). Current map is Rust `:8101` / Python fallback `:8103` — stopping `gateway` yields `:8101` refused, `:8103` 200. Valid rollback is revert + recreate, not stop-to-fallback (no chat on `:8103` post-B1-deletion).

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8101/health
curl -s http://127.0.0.1:8101/health/ready
curl -s -m 5 http://127.0.0.1:8103/health || echo '8103 refused (expected post-stop)'
docker compose ps
```

Expected post-stop (historical map — legacy `:8101` up, Rust `:8103` down):

- `curl :8101/health` → `200`; `curl :8101/health/ready` → `200` with migration `expected == live`.
- `curl :8103` → connection **refused** (NOT a diff script failure — do NOT run `diff_edges.sh` here).
- `ps` scope: `gateway` `exited`, fallback stack `Up`.

Current-map equivalent (Rust `:8101` stopped): `:8101` refused, `:8103` 200 — but this is NOT a valid chat rollback post-B1-deletion; use prior-image revert + recreate instead.

### 2d. Config invocations + ps scope (why both) [STALE — profile removed]

- Historical: `docker compose config --services` (default) hid `gateway-rs` per `profiles: [rust-gateway]`; `--profile rust-gateway config --services` showed it.
- Current (2026-12-13): no `rust-gateway` profile; `gateway` (`:8101`) and `gateway-python-legacy` (`:8103`) both in default set. Use bare `docker compose config --services` + `docker compose ps` for scope.

---

## 3. State-sharing honesty

**Port separation observed; state isolation NOT proven.**

Both edges were 200 concurrently. That observes TCP/port separation only.

Shared state (not isolated):

- **Shared `postgres_data` volume.** `gateway-rs` has no direct PG connection; it reaches platform state via legacy HTTP seams:
  - `rust/gateway/src/providers.rs:317-332` (platform HTTP seam)
  - `rust/gateway/src/routes.rs:640-657` (platform HTTP seam)
  - `rust/gateway/src/live.rs:532` (live seam)
- **Shared Valkey.** Idempotency `SET NX` keys + reservation counters are read/written by both sides.
- **Shadow writes mutate the shared ledger even with test identities.** Shadow reserve / pool-breach / prompt-log writes land in the same Postgres ledger and the same Valkey keyspace. Test identities scope *rows*, not *isolation* — the ledger, sequences, counters, and Valkey keys are shared.

Do not claim "shadow causes no shared-state mutation." Correct claim: shadow with test identities avoids *customer-identity* collision; it does not avoid shared-ledger/Valkey mutation.

---

## 4. Fail-open conditioner (no-double-accounting basis)

The no-double-accounting basis is valid **ONLY when Valkey is healthy**. State the conditioner explicitly on every citation:

- Both sides **fail open** on Valkey outage:
  - `backend/src/tollms/services/reliability/idempotency.py:139-148`
  - `rust/gateway/src/idempotency.rs:230`
- On Valkey outage, duplicate executions **execute** (idempotency not enforced). The "duplicate → 409/Wait, no second charge" guarantee does not hold during an outage.
- Rollback reasoning that assumes "replayed webhook is safe because idempotent" MUST carry the conditioner: **"provided Valkey healthy; during Valkey outage duplicates execute."**

Any runbook step relying on idempotency without this conditioner is incorrect.

---

## 5. In-flight semantics: drop ≠ drain

- **Drop ≠ drain.** Stopping `gateway-rs` drops in-flight Rust-edge requests; it does not drain them.
- **Durable rows exist on legacy:** legacy lifespan sweep marks `QUEUED`/`RUNNING` → `FAILED` (`backend/apps/gateway_app/main.py:58-80`). A request killed mid-flight on the Rust edge that already created a legacy row will be swept to `FAILED` by legacy lifespan — that is expected, not corruption.
- **Grace periods differ:** `gateway-rs` `stop_grace_period` 30s vs legacy default 10s (`docker-compose.yml` — cite file + `stop_grace_period` symbol on `gateway-rs`; line numbers drift). Unexecuted stop gives **no drain evidence** — do not infer drain behavior from config values.
- **Duplicate-of-in-flight → 409/Wait** covers *duplicates*, not the killed original. The original may time out client-side while its row goes `FAILED` via sweep; a same-key retry then hits the failed-claim path.
- **Failed-claim same-key retry → 422** (not 409, not corruption). A retry with the same idempotency key after the original failed returns 422 failed-claim. Treat 422 as the expected failed-claim signal, not as ledger corruption and not as a 409 duplicate.

In-flight kill test is DEFERRED (never executed). No drain claim is proven.

---

## 6. Guard-order + media split (:8101 Rust vs :8103 Python fallback)

Current topology (2026-12-13): Rust `gateway` is the live edge on `:8101`; Python `gateway-python-legacy` is the B2/media fallback on `:8103`; platform on `:8000`. Pre-2026-12-13 notes in this file that label `:8101` legacy / `:8103` Rust are stale — read them swapped.

Shared guard evaluation order (both sides): owner → enabled/expired → IP → allow-list → PG-spend → pools → Valkey. The *order* is shared; the *denial status* is not:

- **Public Rust edge (`:8101`) denies 403, never 404-oracle** — `rust/gateway/src/routes.rs:528-538`. Expect `403` on guard denial at `:8101`.
- **Python fallback (`:8103`) uses 404 oracle** — `backend/src/tollms/services/gateway/key_policy.py:309-314`. Expect `404` oracle on guard denial on the Python path.

Media routing (by design, not a regression):

- Rust `:8101` returns **422** for media (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` → `not_implemented` at `rust/gateway/src/routes.rs:3238-3242`, 422 envelope). Python `:8103` remains the media path.

When verifying post-rollback behavior, expect the Rust 403 convention on `:8101` (not 404), and 422 on Rust media (not 501, not parity failure). Do not flag 403-vs-404 or 422-media differences across edges as regressions — both splits are known by design.

---

## 7. No-corruption scope

Supported "no orphaned volume / no DDL" claim:

- `gateway-rs` declares **no volumes** (`docker-compose.yml` — cite file + `gateway-rs` service block; line numbers drift) and has **no direct PG connection** (HTTP seams + Valkey only — see §3 cites). That supports "stop leaves no orphaned volume and issues no DDL."

Valkey residue — inference, not proven fact:

- Credref keys carry ≤60s TTL + `GETDEL` consumption. Drain-wait reasoning ("residue self-clears within ~60s") is **TTL inference** — the 60s drain wait was **never executed**. State it as inference every time, never as observed.

---

## 8. Evidence appendix (transcribed from rehearsal sessions — re-verifiable)

> Transcribed from the W4-04 rehearsal report sessions dated 2026-12-12/13. Not fresh output from this runbook write. Re-verify via the commands in §2a/§2c.

- `docker compose config --services` (default profile): **11 services**, `gateway-rs` absent (hidden by profile).
- `docker compose --profile rust-gateway config --services`: **12 services**, `gateway-rs` present.
- `curl :8101/health` → `200`.
- `curl :8101/health/ready` body → `200` with migration `expected == live == db12_index_debt_close`.
- `curl :8103/health` (concurrent) → `200` with body (Rust edge identifier in body per rehearsal report). [STALE PORT MAP: pre-2026-12-13; current map is Rust `:8101` live edge, Python `:8103` fallback — see §6.]
- `docker compose --profile rust-gateway ps` (pre-stop): all `Up`; legacy containers `Up ~38h`, `gateway-rs` `Up ~6h` (approx per rehearsal transcript).
- Post-stop block (`stop gateway-rs`, refused-`:8103`, re-verify `:8101`, post-stop `ps`): **no output — NOT performed**.

Re-run §2a now to confirm the read-only bases still hold; §2b/§2c remain the deferred reversion.

---

## 9. Files / links

- Procedure: `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` §76-113.
- Missing gates: `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` §115-119.
- Cutover gates (gate 2 OPEN): `docs/quality/CUTOVER_CHECKLIST.md:25`; harness gate ref `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md:78`.
- Compose profiles: `docker-compose.yml` — `gateway-rs` service `profiles` + `stop_grace_period` symbols (line numbers drift; cite by symbol).
- Inventory: W5-03 inventory (rust-gateway KEEP surface — cite by document/symbol).
- Retention decision: W5-04 KEEP decision (gateway-rs retained; rollback target stays valid).
- Code cites (pinned per review): `rust/gateway/src/providers.rs:317-332`, `rust/gateway/src/routes.rs:640-657`, `rust/gateway/src/live.rs:532`, `backend/src/tollms/services/reliability/idempotency.py:139-148`, `rust/gateway/src/idempotency.rs:230`, `backend/apps/gateway_app/main.py:58-80`, `backend/src/tollms/services/gateway/key_policy.py:309-314`, `rust/gateway/src/routes.rs:528-538`.

---

## Deployment (future production — ALL steps REQUIRE a real prod target + owner authorization; none executed, none scheduled)

> **REQUIRED-ABSENT: no production target exists, no owner authorization granted, no deployment executed, none scheduled.** Everything below is a plan placeholder only.

### Preconditions (all REQUIRED-ABSENT)

- **Prod target (REQUIRED-ABSENT):** named host/cluster/region, orchestration platform, and network path for prod traffic. None exists.
- **Secrets management (REQUIRED-ABSENT):** prod secret store + rotation procedure for `SERVICE_JWT_SECRET` and all service credentials. Dev `.env` values must never be reused.
- **Image registry + digests (REQUIRED-ABSENT):** registry URL, image tags, and pinned digests for `gateway-py` and `gateway-rs` builds. No prod images published.
- **Migration plan (REQUIRED-ABSENT):** which Alembic head prod must run, who applies it, and the pre-cutover `expected == live` check procedure.
- **Observability sink (REQUIRED-ABSENT):** log/metrics/trace destination, dashboards, and alert routes for cutover and rollback windows.

### Configuration — env deltas vs local compose (all values REQUIRED-ABSENT)

- Local compose values (`127.0.0.1` ports `:8101`/`:8103`, dev secrets, profile gating) are **NOT production values** and must not be copied to prod.
- `SERVICE_JWT_SECRET` split: prod requires distinct, store-managed secrets per trust boundary with rotation — exact names/values **REQUIRED-ABSENT**.
- Per-service URLs (public edge, internal legacy base, readiness endpoints): prod hostnames/ports/TLS termination **REQUIRED-ABSENT**.

### Routing — traffic shift gateway-py → gateway and back (all actions REQUIRED-ABSENT)

- Shift mechanism (DNS / load-balancer weight / reverse-proxy route): **REQUIRED-ABSENT**.
- Shift back follows the same mechanism in reverse; authoritative rollback is prior-image revert + recreate (NOT port swap — port swap is invalid post-B1-deletion since `:8103` has no chat): **REQUIRED-ABSENT**.
- **Health gates that must pass first:** Rust-edge `:8101`-equivalent prod health 200, Python-fallback `:8103`-equivalent prod health+ready 200 with migration `expected == live`, and the ready-gate definition below — all **REQUIRED-ABSENT** until prod targets exist.

### Health verification — ready-gate prerequisite (MISSING)

- The shared ready-gate definition is still **MISSING per cutover gate 3**. No prod traffic shift is authorized until it is defined and green. Name it here as the blocking prerequisite.

### Rollback trigger + steps

- **Trigger:** failed health gate, error-budget breach, or owner call — thresholds **REQUIRED-ABSENT**.
- **Steps:** prior-image revert + `recreate` of the Rust `gateway` container (§2b stop/disable Rust edge adapted: service `gateway` on `:8101`, no `--profile rust-gateway` flag — that profile no longer exists; §2c re-verify; §5 in-flight expectations; §6 guard/media-split expectations), executed against the prod router instead of local compose — all **REQUIRED-ABSENT**. Port swap to `:8103` is NOT valid rollback (no chat post-B1-deletion); media stays on Python `:8103` (Rust 422 by design).

### Monitoring + incident handling expectations (all REQUIRED-ABSENT)

- Who watches the shift window, which dashboards/alerts, paging path, and incident log location: **REQUIRED-ABSENT**.
- Post-shift observation window duration and abort criteria: **REQUIRED-ABSENT**.

### Explicit non-production statement

- Local compose values — `127.0.0.1` ports, dev secrets, `--profile rust-gateway` gating — are **NOT production values**. Any future prod plan must replace every one of them with store-managed prod values under owner authorization.

---

## Appendix R — Executed timed rehearsal (2026-12-13, shadow-only, --no-deps variant)

> **LOCAL-ONLY — local Docker stack only, no prod traffic, no prod target. Cutover is UNAUTHORIZED. Full cutover rehearsal still DEFERRED (no prod).**

### Baseline (pre-stop, read-only)

- `gateway-rs` (shadow): `Up 59s`, healthy.
- Legacy stack: `Up since 2026-12-12` (pre-existing, untouched).
- Platform: `Up`.
- All three `/health`/`ready` endpoints returned `200` (`:8101`, `:8000`, `:8103`).

### Build-only

- `docker compose --profile rust-gateway build gateway-rs`: `2s`, fully cached.

### Recreate (shadow-only)

- Recreate run with `--no-deps`: only the `gateway-rs` container was touched; legacy + platform left running.

### Rollback — stop (timed)

- `stop` at `04:36:45Z`.
- Post-stop: `:8103` connection refused (curl exit `7`, expected); `:8101` `200`; `:8000` `200`.
- Duration: `0s`.

### Recovery — start (timed)

- `start` at `04:36:50Z`.
- `:8103` live + ready `200` at `04:36:53Z`.
- Duration: `3s` (includes intentional `3s` sleep before readiness check).

### Untouched proof

- Legacy + platform `StartedAt` timestamps identical before/after — no restart of non-shadow containers.

### Deviation note

- A prior attempt **without** `--no-deps` recreated `platform`/`provider`/`migrate` and was correctly **ABORTED** per the stop rule. Procedure now mandates `--no-deps` for shadow-only stop/start.

### Gate 2 status

- Timed drill **EXECUTED** for shadow-only stop/start. Full cutover rehearsal still **DEFERRED** (no prod).
