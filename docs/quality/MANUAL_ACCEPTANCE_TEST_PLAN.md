# Manual Acceptance Test Plan — LOCAL ONLY (owner-executed)

> **Scope: loopback only.** `http://127.0.0.1:8000` (platform) · `http://127.0.0.1:8101` (legacy gateway edge) · `http://127.0.0.1:8103` (rust shadow edge). No prod, no prod secrets, no prod traffic.
> **You do not execute anything in this file except by your own hand as the authorized owner.** Every item below is unchecked; you fill in PASS/FAIL + evidence.
> **Never print, paste, log, or persist passwords, tokens, API keys, credential refs, or secrets.** Record only names, UUIDs you created, HTTP statuses, and redacted body shapes.

## 0. Baseline (read before running)

- Tracker of record: `docs/quality/REQUIREMENT_TRACKER.md` (Part 9 mission table + WS0–W8).
- Runbook of record: `docs/quality/ROLLBACK_RUNBOOK.md` (§2a read-only baseline, §2b/§2c DEFERRED reversion, §6 oracle split, §7 no-orphan scope).
- Evidence index: `docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_EVIDENCE.md` + `docs/quality/orchestration/FINAL_ACCEPTANCE_REPORT.md`.
- Endpoint inventory: `docs/quality/discovery/backend-API_ENDPOINT_INVENTORY.md` (§B in-app gateway, §E keys/budgets, §G guardrails, §I prompt-logs, §J request-logs/shares, §N health, §O internal seams).
- Cutover gates: `docs/quality/CUTOVER_CHECKLIST.md` (gates 1–6 OPEN; cutover NOT authorized).
- Differential harness: `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md` (§1 read-only `scripts/differential/diff_edges.sh`, §2 live-run table, §4 rollback path).

## 1. Prerequisites (all must be true before F-01)

### 1.1 Stack healthy (how to check)

```bash
docker compose -p tollms config --quiet && echo CONFIG_OK
docker compose -p tollms ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/health/ready
curl -fsS http://127.0.0.1:8101/health
curl -fsS http://127.0.0.1:8101/health/ready
curl -fsS http://127.0.0.1:8103/health
```

- Expected: `CONFIG_OK`; `ps` shows `postgres/valkey/platform-workspace/gateway-python-legacy` Up (shadow `gateway-rs` Up only under `--profile rust-gateway`); each health curl exits 0.
- Health sources: `backend/src/tollms/api/health/router.py:60` (`GET /health`), `:65-110` (`GET /health/ready`), `:113-138` (`GET /health/cache`); compose healthchecks hit `/health/ready`.
- Ready-body authorities differ by design: `:8000/:8101` gate on Postgres + alembic head match; `:8103` gates on Valkey + downstream reachability (`rust/gateway/src/routes.rs:216-256`). Same `ok`/`healthy` words, different key sets — INFO, not FAIL (harness §3).

### 1.2 Authorized test account + test-only identities

- You run as an **authorized local account** (e.g. the QA/local user you own). Log in via the app (`http://localhost:3000/login`) or API login; keep session cookies in a temp jar, never in this file:
  ```bash
  # example shape only — fill values from your own local env file at runtime
  curl -s -c /tmp/mat-cookies.txt -H 'Content-Type: application/json' \
    -d '{"email":"<LOCAL_TEST_EMAIL>","password":"<READ_FROM_LOCAL_ENV_FILE>"}' \
    http://127.0.0.1:8000/api/v1/auth/login
  ```
  Expected: `200` + `Set-Cookie` names only (record names, never values). Trace: `backend/src/tollms/api/auth/router.py:120` login, `:181` refresh, `:201` logout, `:218` me.
- Internal endpoints need the service credential. Export it from your **gitignored local env file** (mode 600); never echo it:
  ```bash
  set -a; source /path/to/your/gitignored-local.env; set +a
  # uses $INTERNAL_SERVICE_TOKEN in Authorization header below; never print it
  ```
  Auth rule: Bearer wins over `X-Internal-Token`; missing/invalid → `401`; unconfigured shared token → `503` (`backend/src/tollms/api/internal_auth.py:63-66,95-106`).
- **Test-only identities:** create one throwaway user-scoped key / pool / conversation prefixed `mat-` for this run. Scope every internal call to that identity. **Clean up only your own records** (delete/revoke the `mat-*` key, pool, conversation you made). Never wipe, migrate, reseed, or `DROP` the shared dev DB.

### 1.3 Secret-safety rules (binding)

- Passwords/tokens/keys/credential-refs: **use from env, never write down.** `curl -v` output must be redacted before saving as evidence.
- Evidence per item = command (with `<REDACTED>` placeholders) + exit code + status code + redacted body shape (field names + value kinds, e.g. `"hold_id": "<uuid>"`), never secret values.

---

## 2. Functional checks (F-01..F-32) — owner runs each

Conventions: `OWNER:` = you execute. `EXPECT:` = required result. `CLEANUP:` = remove only your `mat-*` records. Check one box per item.

### Wave A — Contract spot-checks

#### F-01 Platform liveness contract — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health`
- `EXPECT:` `200`; body shape `{"status":"ok", ...}` (no auth).
- `CLEANUP:` none (read-only). Evidence: ______

#### F-02 Platform readiness + migration gate — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s http://127.0.0.1:8000/health/ready`
- `EXPECT:` `200` with `migration.expected == migration.live` (e.g. head `db12_index_debt_close`); `database: reachable`. Mismatch → `503` is correct fail-closed, record it as FAIL with body.
- Trace: `api/health/router.py:65-110`. `CLEANUP:` none. Evidence: ______

#### F-03 Legacy edge health parity shape — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s http://127.0.0.1:8101/health; echo; curl -s http://127.0.0.1:8101/health/ready`
- `EXPECT:` both `200`; `/health/ready` carries Python key set (`database`, `migration`, `catalog_seeded`) — shape INFO vs `:8103`, not a failure.
- `CLEANUP:` none. Evidence: ______

#### F-04 Internal auth gate (no token → 401) — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:8000/internal/v1/spend-snapshot?scope_type=user&scope_id=<YOUR_TEST_USER_UUID>'` (no auth header)
- `EXPECT:` `401` with error-envelope shape (`detail`/`code` fields, no data leak). If `503`, service auth is unconfigured — stop and fix env, do not proceed to Wave F/G.
- Trace: `api/internal_auth.py:95-106`. `CLEANUP:` none. Evidence: ______

### Wave B — Gateway chat + SSE paths on :8101

Session = your cookie jar (`-b /tmp/mat-cookies.txt`). Chat schema: `backend/src/tollms/api/gateway/schemas.py:12-33` (`provider_id`, `model_id`, `key_id?`, `conversation_id?`, `message` non-blank, `client_key?` ≤64). Routes: `api/gateway/router.py:67,80,99,110,117,124`.

#### F-05 Sync chat — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  curl -s -b /tmp/mat-cookies.txt -H 'Content-Type: application/json' \
    -d '{"provider_id":"<PROVIDER_UUID>","model_id":"<MODEL_UUID>","key_id":"<MAT_KEY_UUID>","message":"mat ping 05"}' \
    http://127.0.0.1:8101/api/v1/gateway/chat
  ```
- `EXPECT:` `200` `ChatResponse` shape (`conversation_id`, `message_id`, `content`, token counts, `input_cost/output_cost/total_cost` decimal-strings, `usage_estimated` bool). Save returned `conversation_id` as `<MAT_CONV>` for F-06..F-08.
- `CLEANUP:` keep `<MAT_CONV>` until F-08, then delete per F-08 note. Evidence: ______

#### F-06 SSE stream start — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  curl -sN -b /tmp/mat-cookies.txt -H 'Content-Type: application/json' -H 'Accept: text/event-stream' \
    -d '{"provider_id":"<PROVIDER_UUID>","model_id":"<MODEL_UUID>","key_id":"<MAT_KEY_UUID>","conversation_id":"<MAT_CONV>","message":"mat stream 06","client_key":"mat-06-<RAND>"}' \
    http://127.0.0.1:8101/api/v1/gateway/stream | head -c 2000; echo
  ```
- `EXPECT:` `200` `text/event-stream` with `data:` frames (progress then terminal frame). Dropping the connection must not 500 — server generation continues.
- `CLEANUP:` none yet. Evidence: ______

#### F-07 Reattach to stream — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -sN -b /tmp/mat-cookies.txt -H 'Accept: text/event-stream' http://127.0.0.1:8101/api/v1/gateway/stream/<GENERATION_ID_FROM_F06> | head -c 2000; echo`
- `EXPECT:` `200` event-stream (current partial first, then live deltas); unknown UUID → `404`.
- Trace: `router.py:99-107`. `CLEANUP:` none yet. Evidence: ______

#### F-08 Generation status — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8101/api/v1/gateway/generations/<GENERATION_ID_FROM_F06>`
- `EXPECT:` `200` `ActiveGenerationRead` (`generation_id`, `message_id`, `conversation_id`, `status`, `current_content`). Then delete own conversation: `curl -s -X DELETE -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/conversations/<MAT_CONV> -o /dev/null -w '%{http_code}\n'` → `204`.
- `CLEANUP:` conversation deleted (your record only). Evidence: ______

#### F-09 Chat pickers (keys + models) — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8101/api/v1/chat/keys | head -c 1000; echo` ; `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8101/api/v1/chat/models?key_id=<MAT_KEY_UUID> | head -c 1000; echo`
- `EXPECT:` both `200` lists (`ChatKeyRead`: id/name/scope, never secrets; model list capability-filtered). Empty list is valid for a fresh test user — record as PASS with `[]`.
- `CLEANUP:` none. Evidence: ______

### Wave C — Spend / pool visibility

#### F-10 Per-key analytics — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt 'http://127.0.0.1:8000/api/v1/keys/<MAT_KEY_UUID>/analytics?preset=7d' | head -c 1500; echo`
- `EXPECT:` `200` `KeyAnalytics` roll-up (requests/tokens/spend fields; never payloads). Trace: `api/keys/router.py:159-167`.
- `CLEANUP:` none. Evidence: ______

#### F-11 Routing decisions — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/keys/<MAT_KEY_UUID>/routing/decisions | head -c 1500; echo`
- `EXPECT:` `200` decision list shape (route/audit fields). Empty = PASS with `[]` for an unused test key.
- `CLEANUP:` none. Evidence: ______

#### F-12 Pools list + pool events — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/budgets/pools; echo` then `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/budgets/pools/<MAT_POOL_ID>/events; echo`
- `EXPECT:` `200` pool list; events `200` list shape. If your user has no pool, create one throwaway via `POST /api/v1/budgets/pools` then `DELETE /api/v1/budgets/pools/<id>` (`204`) as cleanup. Trace: `api/budgets/router.py:17,24,31,48,55`.
- `CLEANUP:` delete only the `mat-*` pool you created. Evidence: ______

#### F-13 Spend summary visibility — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/analytics/summary | head -c 1500; echo`
- `EXPECT:` `200` KPI shape (`total_spend`, requests, tokens; zero-data shows zeros, not 500).
- `CLEANUP:` none. Evidence: ______

### Wave D — Guardrail decisions

Trace: `api/guardrails/router.py:52,96,109,182`; eval seam `api/evals/internal.py:155-210`.

#### F-14 Policies + effective — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/guardrails | head -c 1000; echo` ; `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/guardrails/effective | head -c 1000; echo`
- `EXPECT:` both `200` (`PolicyRead[]`; `EffectiveRead` with policies + deciding fields).
- `CLEANUP:` none. Evidence: ______

#### F-15 Triggers — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/guardrails/triggers | head -c 1000; echo`
- `EXPECT:` `200` `TriggerRead[]` (empty = PASS for a quiet test identity).
- `CLEANUP:` none. Evidence: ______

#### F-16 Policy dry-run test — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt -H 'Content-Type: application/json' -d '{"content":"mat dry run sample","stage":"pre"}' http://127.0.0.1:8000/api/v1/guardrails/<POLICY_ID>/test; echo`
- `EXPECT:` `200` `TestResult` shape (verdict/action, no side effects). If no policy exists, record `SKIP (no policy)` — do not create prod-like policies; use an existing or skip.
- `CLEANUP:` none (dry-run writes nothing). Evidence: ______

### Wave E — Ledger / prompt-log effects

#### F-17 Request-logs list — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/request-logs | head -c 1500; echo`
- `EXPECT:` `200` cursor-page shape (rows or empty; never payload secrets).
- `CLEANUP:` none. Evidence: ______

#### F-18 Prompt-logs list + detail — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/prompt-logs/logs | head -c 1500; echo` then detail on one own row if present: `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8000/api/v1/prompt-logs/logs/<OWN_LOG_ID> | head -c 1000; echo`
- `EXPECT:` `200` `LogList` then `200` `LogDetail` (or empty list = PASS for fresh identity). Trace: `api/prompt_logging/router.py:50,126`.
- `CLEANUP:` none (reads only). Evidence: ______

#### F-19 Internal ledger-append adopt (test identity) — [ ] PASS / [ ] FAIL
- `OWNER:` send one `request_logs` append with your test `request_id` twice (same envelope + same `X-Request-ID`):
  ```bash
  RID="mat-ledger-$(date +%s)"; \
  curl -s -H "Authorization: Bearer <REDACTED>" -H "X-Request-ID: $RID" -H 'Content-Type: application/json' \
    -d "{\"target\":\"request_logs\",\"request_id\":\"$RID\",\"row\":{\"request_id\":\"$RID\",\"source\":\"manual-acceptance\"}}" \
    http://127.0.0.1:8000/internal/v1/ledger-append; echo; \
  curl -s -H "Authorization: Bearer <REDACTED>" -H "X-Request-ID: $RID" -H 'Content-Type: application/json' \
    -d "{\"target\":\"request_logs\",\"request_id\":\"$RID\",\"row\":{\"request_id\":\"$RID\",\"source\":\"manual-acceptance\"}}" \
    http://127.0.0.1:8000/internal/v1/ledger-append; echo
  ```
- `EXPECT:` first `200` `{"target":"request_logs","deduped":false,...}`; second `200` `{"deduped":true,...}` same id (adopt-not-conflict, no 409). Trace: `api/request_logs/internal.py:361-394`.
- `CLEANUP:` ledger rows are audit history — leave the two `mat-*` rows, record their ids; do not purge. Evidence: ______

### Wave F — Budget hold reserve → settle / refund (internal, test identity)

Schemas: `api/budgets/internal.py:48-68` (reserve needs `scope_type/scope_id/amount_micros/request_id`; settle needs `hold_id/tokens/actual_cost_usd`; refund `reason ∈ cancel|fail|timeout|duplicate`). Valid scopes: `user|org|key|agent` (`models/budgets.py:34`).

#### F-20 Reserve (201) — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  RID="mat-hold-$(date +%s)"; \
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d "{\"scope_type\":\"user\",\"scope_id\":\"<YOUR_TEST_USER_UUID>\",\"amount_micros\":1000,\"request_id\":\"$RID\"}" \
    http://127.0.0.1:8000/internal/v1/budget-reserve; echo
  ```
- `EXPECT:` `201` `BudgetHoldOut` (`hold_id` uuid, `status: held`). Save `<HOLD_A>`.
- `CLEANUP:` settled/refunded below — do not orphan. Evidence: ______

#### F-21 Spend-snapshot shows open hold — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -H "Authorization: Bearer <REDACTED>" 'http://127.0.0.1:8000/internal/v1/spend-snapshot?scope_type=user&scope_id=<YOUR_TEST_USER_UUID>'; echo`
- `EXPECT:` `200` (`spent_micros`, `spent_usd` string, `ledger_micros`, `open_holds_micros ≥ 1000` while `<HOLD_A>` is held).
- `CLEANUP:` none. Evidence: ______

#### F-22 Settle held → settled — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d "{\"hold_id\":\"<HOLD_A>\",\"tokens\":10,\"actual_cost_usd\":\"0.001\",\"request_id\":\"mat-settle-$(date +%s)\"}" \
    http://127.0.0.1:8000/internal/v1/budget-settle; echo
  ```
- `EXPECT:` `200` same `hold_id`, `status: settled`. Trace: `internal.py:186-225` (single-txn + `hold.settled` outbox).
- `CLEANUP:` hold is terminal — record id, no delete. Evidence: ______

#### F-23 Refund path (fresh hold) + pool-check — [ ] PASS / [ ] FAIL
- `OWNER:` reserve a second hold `<HOLD_B>` as in F-20 with a new `request_id`; then:
  ```bash
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d "{\"hold_id\":\"<HOLD_B>\",\"request_id\":\"mat-refund-$(date +%s)\",\"reason\":\"cancel\"}" \
    http://127.0.0.1:8000/internal/v1/budget-refund; echo; \
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d "{\"key_id\":\"<MAT_KEY_UUID>\",\"user_id\":\"<YOUR_TEST_USER_UUID>\",\"estimated_cost_usd\":\"0.001\"}" \
    http://127.0.0.1:8000/internal/v1/pool-check; echo
  ```
- `EXPECT:` refund `200` `status: refunded`; pool-check `200` `{"breached":false}` (or `true` with `reason: pool_limit_exceeded:<scope>` + `pool_id` if your test pool is breached — either is PASS if shape holds).
- `CLEANUP:` both holds terminal; record ids. Evidence: ______

### Wave G — Credential mint / redeem round-trip (internal)

Trace: `api/keys/internal.py:304-354` (60 s TTL, single-use `GETDEL`, 404 miss, 403 binding mismatch; never logs material).

#### F-24 Mint — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d "{\"provider_id\":\"<TEST_PROVIDER_UUID>\",\"request_id\":\"mat-cred-$(date +%s)\",\"purpose\":\"manual-acceptance\"}" \
    http://127.0.0.1:8000/internal/v1/credential-mint; echo
  ```
- `EXPECT:` `200` `{"credential_ref":"<OPAQUE>","expires_at":"<ts>"}`. Save ref in memory only for F-25; never write it down.
- `CLEANUP:` redeemed in F-25 (single-use drains it). Evidence (ref redacted): ______

#### F-25 Redeem round-trip + single-use — [ ] PASS / [ ] FAIL
- `OWNER:` redeem once with the same `request_id`, then redeem again:
  ```bash
  curl -s -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d '{"credential_ref":"<FROM_F24>","request_id":"<SAME_RID_AS_F24>","purpose":"manual-acceptance"}' \
    http://127.0.0.1:8000/internal/v1/credential/redeem | head -c 500; echo; \
  curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d '{"credential_ref":"<FROM_F24>","request_id":"<SAME_RID_AS_F24>","purpose":"manual-acceptance"}' \
    http://127.0.0.1:8000/internal/v1/credential/redeem
  ```
- `EXPECT:` first `200` with `provider_type` + `provider_id` (material shape, redact values); second `404` (already-redeemed). Never log the returned credentials.
- `CLEANUP:` ref is consumed — nothing to delete. Evidence (redacted): ______

### Wave H — Generation lifecycle: cancel / reattach / restart

#### F-26 Cancel — [ ] PASS / [ ] FAIL
- `OWNER:` start a stream as in F-06 with `client_key: mat-cancel-<RAND>`, then in a second shell: `curl -s -X POST -b /tmp/mat-cookies.txt http://127.0.0.1:8101/api/v1/gateway/generations/<NEW_GENERATION_ID>/cancel; echo`
- `EXPECT:` `200` `GenerationCancelRead` (`generation_id`, `message_id`, `status: cancelled|failed`). Cooperative cancel — record final status verbatim.
- Trace: `router.py:110-114`. `CLEANUP:` none (terminal row stays as audit). Evidence: ______

#### F-27 By-client lookup (idempotent adopt) — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -b /tmp/mat-cookies.txt http://127.0.0.1:8101/api/v1/gateway/generations/by-client/mat-cancel-<RAND>; echo`
- `EXPECT:` `200` `ActiveGenerationRead` for the F-26 generation (same `generation_id`); unknown key → `404`.
- `CLEANUP:` none. Evidence: ______

#### F-28 Restart via regenerate — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -X POST -b /tmp/mat-cookies.txt -H 'Content-Type: application/json' -d '{"key_id":"<MAT_KEY_UUID>"}' http://127.0.0.1:8000/api/v1/messages/<OWN_ASSISTANT_MESSAGE_ID>/regenerate; echo`
- `EXPECT:` `200` regenerate accepted (sibling/queue shape); concurrent-regen conflict → `409` is also correct (record which). Trace: inventory §F `POST .../regenerate:78 (200)`.
- `CLEANUP:` keep generated siblings; delete only the `mat-*` conversation at the end (`DELETE .../conversations/<id>` → `204`). Evidence: ______

### Wave I — Shadow :8103 health comparison (read-only)

#### F-29 :8103 health bodies — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s http://127.0.0.1:8103/health; echo; curl -s http://127.0.0.1:8103/health/ready; echo; curl -s http://127.0.0.1:8103/health/cache; echo`
- `EXPECT:` all `200`; `status` words match `:8101` (`ok`/`healthy`); key sets differ by design (rs-only `valkey/broker/invoke/catalog`, py-only `database/migration/catalog_seeded`) — record as INFO. Trace: `routes.rs:174-188,216-256`.
- `CLEANUP:` none. Evidence: ______

#### F-30 Differential script (read-only) — [ ] PASS / [ ] FAIL
- `OWNER:` `./scripts/differential/diff_edges.sh --py http://127.0.0.1:8101 --rs http://127.0.0.1:8103; echo "EXIT:$?"`
- `EXPECT:` `EXIT:0` + `3/3 endpoints PASS` (codes + status words only; shape diffs INFO). Script is GET-only, loopback-guarded (`diff_edges.sh`).
- `CLEANUP:` none. Evidence: ______

### Wave J — Rollback dry-observations (NO restarts, NO stops)

> You observe only. `docker stop/restart/rm`, `compose stop`, and any `:8103` removal are **NOT performed** here. The timed stop + post-stop re-verify remain CUTOVER gate 2 OPEN (runbook §2b/§2c DEFERRED).

#### F-31 Profile-gating dry-observation — [ ] PASS / [ ] FAIL
- `OWNER:` `docker compose config --services | sort; echo ---; docker compose --profile rust-gateway config --services | sort`
- `EXPECT:` default set hides `gateway-rs` (11 services); `--profile rust-gateway` shows it (12 services). Read-only `config` only — no `up/down/stop`.
- Trace: runbook §2d. `CLEANUP:` none (nothing changed). Evidence: ______

#### F-32 Dependency + volume dry-observation — [ ] PASS / [ ] FAIL
- `OWNER:` `docker compose --profile rust-gateway config | grep -A6 'gateway-rs:' | head -c 1500; echo` (inspect `depends_on`, `stop_grace_period`, volumes)
- `EXPECT:` `gateway-rs` declares no own volumes (no orphaned volume on removal), `depends_on` chain visible, `stop_grace_period: 30s` noted. **No drain claim** — unexecuted stop gives no timing evidence (runbook §5). Record values, change nothing.
- `CLEANUP:` none. Evidence: ______

---

## 3. Invalid / negative cases (U-01..U-07) — owner runs each

Use the same test identity. All URLs loopback-only. `401/404/422` shapes = error envelope (no stack traces, no secret leak).

#### U-01 Bad scope_type → 422 — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <REDACTED>" 'http://127.0.0.1:8000/internal/v1/spend-snapshot?scope_type=bogus&scope_id=<YOUR_TEST_USER_UUID>'`
- `EXPECT:` `422` (`unknown scope_type`). Valid scopes only: `user|org|key|agent`.
- `CLEANUP:` none. Evidence: ______

#### U-02 Expired / already-redeemed ref → 404 — [ ] PASS / [ ] FAIL
- `OWNER:` redeem the F-24 ref a third time, or mint one, wait >60 s, then redeem: expect `curl ... /internal/v1/credential/redeem` → `404`.
- `EXPECT:` `404` (`credential ref unknown, expired, or already redeemed`). Trace: `keys/internal.py:336-338`.
- `CLEANUP:` none. Evidence: ______

#### U-03 Double-settle → adopt, no double-move — [ ] PASS / [ ] FAIL
- `OWNER:` re-POST F-22 settle with the same `<HOLD_A>` + a new `request_id`.
- `EXPECT:` `200` same `hold_id`, `status` still `settled` (replay returns current row, no second `hold.settled` event, no double charge). Trace: `budgets/internal.py:202-205`.
- `CLEANUP:` none. Evidence: ______

#### U-04 Malformed UUID → 422 — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <REDACTED>" 'http://127.0.0.1:8000/internal/v1/spend-snapshot?scope_type=user&scope_id=not-a-uuid'`
- `EXPECT:` `422` (UUID parse failure; envelope shape).
- `CLEANUP:` none. Evidence: ______

#### U-05 Unknown hold → 404 — [ ] PASS / [ ] FAIL
- `OWNER:`
  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <REDACTED>" -H 'Content-Type: application/json' \
    -d '{"hold_id":"00000000-0000-0000-0000-000000000000","tokens":0,"actual_cost_usd":"0","request_id":"mat-u05"}' \
    http://127.0.0.1:8000/internal/v1/budget-settle
  ```
- `EXPECT:` `404` (`hold ... not found`). Trace: `budgets/internal.py:199-201`.
- `CLEANUP:` none. Evidence: ______

#### U-06 Blank X-Request-ID → 422 (503 only if auth unconfigured) — [ ] PASS / [ ] FAIL
- `OWNER:` repeat F-19 with `-H 'X-Request-ID: '` (blank):
  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <REDACTED>" -H 'X-Request-ID: ' -H 'Content-Type: application/json' \
    -d '{"target":"request_logs","request_id":"mat-u06","row":{"request_id":"mat-u06"}}' \
    http://127.0.0.1:8000/internal/v1/ledger-append
  ```
- `EXPECT:` `422` (`X-Request-ID header is required`). `503` is correct instead **only** if `INTERNAL_SERVICE_TOKEN` is unset (service-auth unconfigured) — record which. Trace: `request_logs/internal.py:58-60`.
- `CLEANUP:` none. Evidence: ______

#### U-07 Whitespace Bearer → 401 — [ ] PASS / [ ] FAIL
- `OWNER:` `curl -s -o /dev/null -w '%{http_code}\n' -H 'Authorization: Bearer    ' 'http://127.0.0.1:8000/internal/v1/spend-snapshot?scope_type=user&scope_id=<YOUR_TEST_USER_UUID>'`
- `EXPECT:` `401` (`invalid internal service token`; whitespace-only candidate never matches). Trace: `internal_auth.py:63-66,95-106`.
- `CLEANUP:` none. Evidence: ______

---

## 4. NON-goals (explicitly not in this plan)

- No production anything: no prod hosts, prod DB, prod keys, or prod traffic. Loopback only; any non-`127.*`/`localhost`/`::1` URL is out of scope (the diff script refuses them too).
- No load / stress / endurance testing (covered separately by `docs/quality/performance/*`; PT-02 is its own lane).
- No traffic cutover, no broker-default flip, no `gateway-rs` deploy/remove, no `SERVICE_JWT_SECRET` rotation, no KEK work (EX-01/EX-02/EX-04, CUTOVER gates 1–6).
- No service restarts, no stop timing, no in-flight-kill test, no Valkey-drain wait without a scheduled window (rollback rehearsal stays gate 2 OPEN per runbook §2b/§2c).
- No DB migrations, wipes, reseeds, or cross-identity deletes (your `mat-*` records only).
- No new eval-executor expectations: eval runs stay fail-closed `NO_EXECUTOR` (BE-04 HOLD) — do not attempt real model execution.

## 5. Acceptance summary (owner completes)

| Group | Total | PASS | FAIL | SKIP (reason) |
|---|---|---|---|---|
| Wave A contract (F-01..F-04) | 4 | | | |
| Wave B gateway (F-05..F-09) | 5 | | | |
| Wave C spend/pool (F-10..F-13) | 4 | | | |
| Wave D guardrails (F-14..F-16) | 3 | | | |
| Wave E ledger (F-17..F-19) | 3 | | | |
| Wave F budget holds (F-20..F-23) | 4 | | | |
| Wave G credentials (F-24..F-25) | 2 | | | |
| Wave H lifecycle (F-26..F-28) | 3 | | | |
| Wave I shadow (F-29..F-30) | 2 | | | |
| Wave J rollback dry (F-31..F-32) | 2 | | | |
| **Functional total** | **32** | | | |
| Invalid (U-01..U-07) | 7 | | | |
| **Grand total** | **39** | | | |

- Owner name / date:
- Verdict (CIRCLE ONE): ACCEPT / ACCEPT WITH FOLLOW-UPS (list IDs) / REJECT (list failing IDs)
- Follow-ups (`file:line` + evidence per item):
- Secret-safety self-check: `rg -i "password|passwd|sk-[A-Za-z0-9]|Bearer [A-Za-z0-9]{8}|BEGIN.*PRIVATE" docs/quality/MANUAL_ACCEPTANCE_TEST_PLAN.md` → no hits (placeholders + `<REDACTED>` only); `git status --porcelain` shows only this file modified; no `git add`/`commit` performed.
