# ToLLma V2 — API Contracts (PROPOSED)

> DESIGN-ONLY. Every endpoint below is **PROPOSED** unless marked EXISTS.
> Conventions (EXISTS, verified):
> - Thin routers: `api/*/router.py` only, logic in `service.py`
>   (EXISTS `backend/src/tollms/api/keys/router.py:27`, `api/conversations/router.py:30`).
> - Error envelope: `{success:false, error:{code,message,retryable,timestamp}}`
>   (EXISTS `backend/src/tollms/core/exceptions.py:1`, `ErrorCode` at `:22`).
> - 404-oracle: cross-owner / non-member access → 404, never 403
>   (EXISTS `backend/src/tollms/api/orgs/common/guards.py:357`, `:366`).
> - Pagination: cursor style like triggers API — `GET ?limit=&cursor=` →
>   `X-Next-Cursor` header (EXISTS `backend/src/tollms/api/guardrails/router.py:119`).
> - Key routes live at `/api/v1/keys` (EXISTS `api/keys/router.py:27`);
>   conversations at `/api/v1/conversations` (EXISTS `api/conversations/router.py:30`).

## Global rules (all PROPOSED endpoints)

- **Auth:** session JWT (`get_current_user`, cookie or Bearer) for `/api/v1/*`;
  API key for `POST /v1/*` public surface; **shared internal token**
  (Bearer, env-only, rotated out-of-band) for embedding internal API — NOT user session.
- **Authorization:** owner check or perm code; failures → 404-oracle (never 403).
  Org perm codes follow existing `orgs` pattern (e.g. `agents.manage`, `kb.manage`,
  `tools.manage`, `eval.manage`, `budget.manage`, `memory.manage`).
- **Tenant scope:** every query filters owner/scope FIRST; response never leaks other tenants.
- **Errors:** existing envelope + `ErrorCode`s (`NOT_FOUND`, `VALIDATION_ERROR`,
  `CONFLICT`, `RATE_LIMITED`, `TIMEOUT`, `STREAM_INTERRUPTED`, `PROVIDER_ERROR`).
  New domain codes only if no existing code fits (prefer reuse).
- **Idempotency:** `Idempotency-Key` header on `POST /v1/*` + `/api/v1/gateway/*`
  (24h TTL; same key + same body → replay stored result; same key + different body → 409 `CONFLICT`).
  `agent_runs.idempotency_key`, `kb_ingest_jobs.idempotency_key` are the backing store.
- **Pagination:** `?limit` (default 50, max 200) + `?cursor=` → `X-Next-Cursor`; same as triggers API.
- **Streaming:** SSE; on interruption emit `{"event":"interrupted","code":"STREAM_INTERRUPTED","trace_id":"…"}` envelope, then close.

## Internal vs public boundary

| Surface | Auth | Purpose |
|---|---|---|
| `/api/v1/*` (session) | user JWT | all management CRUD, inspector, approvals, tests |
| `POST /v1/agents/{id}/invoke` (public) | API key | external callers run an agent; same enforcement chain as gateway (key policy, limits, guardrails, budgets) |
| `POST /v1/embed`, `GET /v1/models\|/health\|/ready` (internal) | shared internal token | gateway/workers call embedding service; never browser-called, never user-scoped |

---

### 1. Routing (PROPOSED)

**`PATCH /api/v1/keys/{id}/routing`** — session auth; owner-or-`keys.manage`; 404-oracle.
Request:
```json
{"enabled": true, "default_model": {"model_id": "…", "provider_id": "…"},
 "prefs": {"cost": 0.5, "quality": 0.3, "latency": 0.2}, "allow_user_override": true}
```
Response `200`: the `key_routing_configs` row.
Errors: 404 (unknown key / not owner), 422 (`VALIDATION_ERROR` — weights must sum ≈ 1).

**`GET /api/v1/keys/{id}/routing`** — same auth; `200` row or `{"enabled": false}` when absent.

**Chat with routing:** when `enabled`, existing chat/completion responses gain:
```json
{"routing_decision": {"selected_model": "…", "reasons": {"cost": 0.5, "latency": 0.2}, "latency_ms": 12, "request_id": "…"}}
```
Full candidate list stays server-side in PROPOSED `routing_decisions` (immutable).

### 2. Reliability (PROPOSED)

- `Idempotency-Key: <uuid>` on `POST /v1/*`, `/api/v1/gateway/*`; stored 24h.
  Replay → `200` + `X-Idempotent-Replay: true`. Body mismatch → `409 CONFLICT`.
- **`GET /api/v1/providers/{id}/reliability`** — session auth; owner-or-`providers.view`.
  Response `200`:
  ```json
  {"breaker": {"state": "closed|open|half_open", "opened_at": null, "failure_count": 0},
   "health": {"status": "healthy|degraded|down", "last_probe_at": "…", "p99_latency_ms": 812}}
  ```
- Streaming interruption envelope (all SSE streams):
  `{"event":"interrupted","code":"STREAM_INTERRUPTED","retryable":true,"trace_id":"…"}`.

### 3. Prompts (PROPOSED) — tables `prompt_templates`, `prompt_versions`, `prompt_associations`

| Method + path | Auth/authz | Request | Response |
|---|---|---|---|
| `POST /api/v1/prompts` | session; personal or org (`prompts.manage` for org) | `{"name","description?","variable_schema?","owner_org_id?"}` | `201` template (no versions yet) |
| `GET /api/v1/prompts?limit&cursor&owner_org_id?&archived?` | session; scope-filtered | — | `200` list + `X-Next-Cursor` |
| `GET /api/v1/prompts/{id}` | session; owner check, 404-oracle | — | `200` template + `current_version` summary |
| `PATCH /api/v1/prompts/{id}` | session; owner | `{"description?","is_archived?"}` (rename allowed while no published version) | `200` template |
| `DELETE /api/v1/prompts/{id}` | session; owner | — | `204` soft-delete (published versions retained) |
| `POST /api/v1/prompts/{id}/versions` | session; owner | `{"system_text?","user_template","params?","slot?","agent_version_id?"}` | `201` immutable version `{version_no, sha256}`; dupe content → `409 CONFLICT` (same sha) |
| `GET /api/v1/prompts/{id}/versions?limit&cursor` | session; owner | — | `200` list (newest first) |
| `POST /api/v1/prompts/{id}/publish` | session; owner | `{"version_no"}` | `200` moves `current_version_id` (target must be a same-template `published` row; unpinned renders resolve the pointer; rollback = publish an older row; archive is terminal) |
| `POST /api/v1/prompts/{id}/render` | session; owner | `{"version_no?","variables": {"name": "…"}}` | `200 {"system_text","user_text","missing": [...]}` — missing required var → `422` |
| `POST /api/v1/prompts/{id}/test` | session; owner | `{"version_no?","variables":{},"model_id?"}` → runs one LLM call, charges key policy | `200 {"output","tokens":{"in","out"},"cost_usd","prompt_log_id","trace_id"}` |
| `POST /api/v1/prompts/{id}/compare` | session; owner | `{"a_version_no","b_version_no","variables":{},"model_id?"}` | `200 {"a":{…},"b":{…}}` same shape as test ×2 |

Lifecycle: draft versions → publish (pointer move) → archive template. Versions never edited/deleted.

### 4. Knowledge bases (PROPOSED) — `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `embedding_models`

| Method + path | Auth/authz | Request | Response |
|---|---|---|---|
| `POST /api/v1/kb` | session; `kb.manage` (org) | `{"name","embedding_model_id","chunking_config?","retrieval_config?","owner_org_id?"}` | `201` KB |
| `GET /api/v1/kb?limit&cursor` | session; scope-filtered | — | `200` list |
| `GET /api/v1/kb/{id}` / `PATCH` / `DELETE` | session; owner | patch: `{"retrieval_config?","chunking_config?"}` (chunking change affects future docs only) | `200` / `204` soft-delete |
| `POST /api/v1/kb/{id}/documents` | session; owner | multipart `file` (+ `Idempotency-Key`); mime/size validated | `202 {"document_id","version_no","job_id","status":"queued"}` |
| `GET /api/v1/kb/{id}/documents?limit&cursor&status?` | session; owner | — | `200` list with `status`, `version_no` |
| `POST /api/v1/kb/{id}/documents/{docId}/reindex` | session; owner | `{"chunking_config?","embedding_model_id?"}` | `202` new ingest job (new chunks; old retained) |
| `POST /api/v1/kb/{id}/embedding-migration` | session; owner | `{"to_model_id"}` | `202 {"migration_id"}` starts dual-write + backfill (§8b/8c ERD) |
| `GET /api/v1/kb/{id}/embedding-migration` | session; owner | — | `200 {"state","total_chunks","indexed_chunks","validation?"}` |
| `POST /api/v1/kb/{id}/embedding-migration/cutover` | session; owner | — | `200` flips the read pin (single UPDATE) after validation gates |
| `POST /api/v1/kb/{id}/embedding-migration/rollback` | session; owner | — | `200` flips the pin back (old rows `stale`, still queryable) |
| `POST /api/v1/kb/{id}/embedding-migration/retire` | session; owner | — | `200` drops the old collection offline after the retention window |
| `DELETE /api/v1/kb/{id}/documents/{docId}` | session; owner | `{"version_no?"}` (omit = all versions) | `204` purge chunks + Qdrant points, tombstone doc row |
| `GET /api/v1/kb/jobs/{jobId}` | session; owner | — | `200 {"state","attempt","last_error","updated_at"}` |
| `POST /api/v1/kb/{id}/retrieve-test` | session; owner | `{"query","top_k?","score_threshold?"}` | `200 {"hits":[{"chunk_id","doc_id","score","chars","metadata_"}]}` — no vectors on wire; authz resolved in PG first (authorized ID set → server-built Qdrant filter → result validation), client filters narrow-only |

Errors: unsupported mime → `422 FILE_NOT_SUPPORTED` (reuse existing code); oversize → `422 MESSAGE_TOO_LONG`-analog (`VALIDATION_ERROR` + message); ingest failure surfaces on doc (`status=failed`, `error`).

### 5. Embedding internal API (PROPOSED)

Auth: `Authorization: Bearer <INTERNAL_EMBED_TOKEN>` (env-only). NOT user session. Called by gateway/workers.

- **`POST /v1/embed`** — `{"model_key":"e5-large-v2","inputs":["…"],"kind":"query|document"}` (batch ≤ 128, each ≤ model max chars).
  → `200 {"model_key","dimensions":1024,"embeddings":[[…]],"tokens":123}`. Unknown key → `404 MODEL_NOT_FOUND`; dim mismatch is server bug → `500`.
- **`GET /v1/models`** → `200 [{"model_key","provider","dimensions","metric","is_active"}]` (from `embedding_models`).
- **`GET /v1/health`** → `200 {"status":"ok","model_keys":[…]}` (liveness; loads nothing heavy).
- **`GET /v1/ready`** → `200` when model weights loaded, else `503 MODEL_UNAVAILABLE` (readiness gate for orchestrator).

### 6. Agents (PROPOSED) — `agents`, `agent_versions`, bindings, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`

CRUD: `POST /api/v1/agents` (`{"name","description?","visibility?","owner_org_id?"}`) → `201`;
`GET /api/v1/agents?limit&cursor` (own + granted + org-visible) → `200`;
`GET/PATCH/DELETE /api/v1/agents/{id}` (soft-delete; 404-oracle on cross-owner).

Versions (immutable): `POST /api/v1/agents/{id}/versions` (`{"instructions","model_config","memory_config?","execution_limits","bindings":{"tools?","kb?","policies?","prompts?"}}`) → `201 {version_no}`;
`POST /api/v1/agents/{id}/versions/{v}/publish` → `200` moves `agents.active_version_id` (must be a same-agent `published` row; invokes without a version pin resolve the pointer) (`draft→published`);
`POST …/rollback` (`{"version_no"}` — pointer move to an older `published` row, never edits) → `200`;
`POST …/archive` → `200` (`published→archived`; terminal — runs referencing it keep history, new runs blocked 409).

Test + inspect: `POST /api/v1/agents/{id}/test` (`{"version_no?","input","conversation_id?"}` + `Idempotency-Key`) → `202 {"run_id","status":"queued"}`;
`GET /api/v1/agents/runs/{runId}` → `200` run + totals;
`GET /api/v1/agents/runs/{runId}/steps?limit&cursor` → `200` step ledger (no bodies; `prompt_log_id`/`trace_id` refs);
**`GET /api/v1/agents/runs/{runId}/events`** (SSE) → run inspector stream (`step.started|step.finished|approval.requested|run.finished`, interrupted envelope on drop).

Approvals: `GET /api/v1/agents/approvals?status=pending…` (decider queue);
`POST /api/v1/agents/approvals/{id}/approve|reject` (`{"comment?"}`) → `200`; expiry via `expires_at` sweeper → `expired`. Run sits in `awaiting_approval` until decided.

Grants: `POST /api/v1/agents/{id}/grants` (`{"grantee_user_id?" XOR `"grantee_team_id?","role":"viewer|editor|runner"}` — exactly one, EXISTS `Team` at `models/organization.py:149`) → `201`; `DELETE /api/v1/agents/{id}/grants/{grantId}` → `204`.

**Public invoke (PROPOSED): `POST /v1/agents/{id}/invoke`** — API-key auth (not session). Same enforcement chain as gateway: key policy + limits + guardrail bindings + budget pools.
Request: `{"input":"…","conversation_id?","idempotency_key?/Idempotency-Key header","model_override?" (only if key routing allows)}`.
→ `202 {"run_id","status":"queued","trace_id"}` (+ SSE variant via `Accept: text/event-stream` reusing inspector events). Run rows record `initiated_by_user_id` (key owner), `owner_*` (agent scope), `api_key_id`, `agent_id` + `agent_version_id` (resolved pointer at invoke), `trace_id`, `started_at`. Errors: key without `runner` grant / out-of-scope → 404-oracle; over budget → `429 RATE_LIMITED`; high-risk step → run parks in `awaiting_approval`.

### 7. Tools + MCP (PROPOSED) — `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`

- `POST /api/v1/tools` (`{"kind":"http|mcp","name","schema_":{…},"timeout_s?","max_concurrency?","risk?","approval_required?","owner_org_id?","mcp_server_id?","secret_id?"}` — `mcp_server_id` required iff `kind='mcp'` (same owner scope, 422 otherwise); `secret_id` → PROPOSED `secrets` row (write-only ref)) → `201`. `schema_` JSON-Schema-validated server-side.
- `GET /api/v1/tools?limit&cursor` / `GET/PATCH/DELETE /api/v1/tools/{id}` (soft-delete; `approval_required=true` forced when `risk=high`).
- `POST /api/v1/tools/{id}/discover` (MCP only) → `200 {"functions":[…]}` probed from server.
- `POST /api/v1/tools/{id}/test-invoke` (`{"args":{…}}` + `Idempotency-Key`) → `200 {"status","latency_ms","error_code?","invocation_id"}` — **args never persisted**; only `args_hash` lands in `tool_invocations`. Secrets resolve server-side from the bound `secrets` row (material stays in the Fernet vault, never in definitions/logs).
- Credentials: `PUT /api/v1/tools/{id}/credential` (`{"secret_id":"…"}` — PROPOSED `secrets` row, same owner scope) → `200`. No secret material accepted on this route — `422` if the value looks like a key.
- MCP servers: `POST/GET/PATCH/DELETE /api/v1/mcp-servers` (`{"name","base_url","transport":"sse|streamable-http","timeout_s?","secret_id?"}`).

### 7b. Secrets (PROPOSED) — `secrets`, `secret_versions`, `secret_access_events`

Write-only material semantics: plaintext is accepted exactly once (create/rotate over TLS) and
never returned, logged, or embedded.

- `POST /api/v1/secrets` (`{"name","kind":"provider|tool|mcp|integration","material":"…","expires_at?","owner_org_id?"}`) → `201 {"id","name","kind","current_version_no":1,"expires_at"}`. Material enters `secret_versions` (Fernet) only.
- `GET /api/v1/secrets?limit&cursor` / `GET /api/v1/secrets/{id}` → metadata + `masked_hint` (last-4 style) only. Cross-owner → 404-oracle.
- `POST /api/v1/secrets/{id}/rotate` (`{"material":"…"}`) → `200` new `current_version_no` (old versions retained, never served).
- `PATCH /api/v1/secrets/{id}` (`{"name?","expires_at?"}`) → `200`. `DELETE` → `204` soft-delete (blocked `409` while bindings or access history exist).
- `GET /api/v1/secrets/{id}/access-events?limit&cursor` → `200` audit ledger (who resolved for which run/tool/test; no material, no args).

### 8. Memory (PROPOSED) — `memory_facts`

- `POST /api/v1/memory` (`{"scope_type":"user|org|agent","scope_id","content":"…","importance?","expires_at?","provenance?","agent_id?"}`) → `201` (content Fernet-encrypted to `content_cipher`, embedded via internal API, upserted to `memory_facts__<model_key>`).
- `GET /api/v1/memory?scope_type&scope_id&limit&cursor&status?` → `200` list (decrypted for owner only).
- `POST /api/v1/memory/{id}/correct` (`{"content":"…"}`) → `201` NEW fact row with `supersedes_id=<old>`; old → `status=corrected`. Never UPDATE.
- `DELETE /api/v1/memory/{id}` → `200` sets `status=deleted` + deletes Qdrant point (tombstone row kept).
- `POST /api/v1/memory/recall-preview` (`{"scope_type","scope_id","query","top_k?"}`) → `200 {"hits":[{"fact_id","score","content","importance"}]}` (read-only preview for agent builder; same tenant-first filter as runtime recall).

### 9. Traces / spans (PROPOSED, read-only)

- `GET /api/v1/traces?scope_type&scope_id&status?&limit&cursor` → `200` list.
- `GET /api/v1/traces/{traceId}` → `200 trace + spans[]` (tree via `parent_span_id`; no bodies anywhere — bodies live in EXISTS `PromptLog`, `prompt_logging.py:137`).
- Retention purge by `started_at`; no user DELETE (privacy erasure flows through existing privacy API).

### 10. Evals (PROPOSED) — `eval_datasets`, `eval_items`, `eval_runs` (+ EXISTS `Score`)

- `POST /api/v1/evals/datasets` (`{"name","owner_org_id?"}`) → `201`.
- `POST /api/v1/evals/datasets/{id}/items` (`{"input_ref","expected"}`; bulk variant accepts `{"items":[…]}` ≤ 500) → `201`.
- `POST /api/v1/evals/datasets/{id}/runs` (`{"target_type":"prompt_version|agent_version|retrieval_config","target_id","model_id?"}`) → `202 {"run_id","status":"queued"}` (async worker; per-item scores → EXISTS `Score`, `scores.py:21`).
- `GET /api/v1/evals/datasets/{id}/runs?limit&cursor` / `GET /api/v1/evals/runs/{runId}` → `200` with `aggregate {pass_rate, avg_score, n}`; drill-down reads existing scores API by run linkage.

### 11. Budgets (PROPOSED) — `budget_pools`, `budget_events`

- `POST /api/v1/budgets/pools` (`{"scope_type":"user|org|key|agent","scope_id","window?","limit_usd","notify_at_pct?"}`) → `201`; dupe `(type,id,window)` → `409 CONFLICT`.
- `GET /api/v1/budgets/pools?scope_type&scope_id` / `PATCH` (adjust cap/notify) / `DELETE` (remove cap) → `200`/`204`.
- `GET /api/v1/budgets/pools/{id}/events?limit&cursor` → `200` (`threshold_exceeded|reset` ledger).
- Enforcement: at spend-check time, pool spend (from `request_logs` + `agent_runs` rollups) vs `limit_usd`; breach → `429 RATE_LIMITED` + `budget_events` row; delivery of the human notification is a later extension via the existing `notifications` table (this API only records the event). Multi-step/agent spend holds outstanding reservations in PROPOSED `budget_holds` (durable mirror of Valkey holds; internal reconciler, no public CRUD — visible via run/step totals and `GET …/events`).

---

## Cross-doc consistency note

Endpoint paths above map 1:1 to tables in `TOLLMA_V2_DATABASE_ERD.md`:
routing → `key_routing_configs`, `routing_decisions`; prompts → `prompt_templates`,
`prompt_versions`, `prompt_associations`; KB → `knowledge_bases`, `kb_documents`,
`kb_chunks`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `kb_ingest_jobs`, `embedding_models`; agents → `agents`, `agent_versions`,
`agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`,
`agent_steps`, `agent_approvals`, `agent_grants`; tools → `tools`, `mcp_servers`,
`tool_credentials`, `secrets`, `secret_versions`, `secret_access_events`, `tool_invocations`; memory → `memory_facts`, `memory_fact_embeddings`; observability →
`traces`, `spans`; evals → `eval_datasets`, `eval_items`, `eval_runs` (+ EXISTS `Score`);
budgets → `budget_pools`, `budget_events`, `budget_holds` (internal reconciler; events are the readable ledger).
Reused EXISTS (no new endpoints here): `guardrail_policies`, `conversations`/`messages`
(`api/conversations/router.py:30`), key policy/limits (`api/keys/router.py:27`),
`PromptLog` (`prompt_logging.py:137`), `Score` (`scores.py:21`), `teams`
(`organization.py:149`), provider credentials (`models/provider.py:79`).
