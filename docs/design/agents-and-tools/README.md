# Agents, Tools, MCP, Approvals, and Secrets — Low-Level Design

## Agents and versions

- **Modules**: `api/agents/{router,service,schemas}.py` (plus `secrets_router`), `api/agent_runs/{router,service,schemas}.py`, `services/agents/{executor,attribution,membership,retrieval}.py`, `services/tools/{registry,mcp,approvals,security}.py`; models `agents.py`, `tools.py`, `secrets.py`.
- **Tables**: `agents` (owner user/org, name, active published version pointer), `agent_versions` (version_no, config/model/provider/prompt/system/instructions, `execution_limits` JSONB, status draft/published/archived, publication/rollback/archive metadata), `agent_grants` (agent_id + grantee scope/permission), `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`.
- **Lifecycle endpoints**: `POST /api/v1/agents`, `GET/PATCH/DELETE`, `POST /{id}/versions`, `GET versions`, `GET version/{no}`, `POST /{id}/publish`, `POST /{id}/rollback`, `POST /{id}/archive`, grants create/list/delete, `GET /{id}/runs`, `GET /runs/{run_id}`, `GET /runs/{run_id}/steps`.
- **Attribution and authorization**: `services/agents/attribution.py` builds explicit run/step attribution (`owner_user_id`, `owner_org_id`, `initiated_by_user_id`, `api_key_id`, `conversation_id`, `trace_id`); `check_can_run`/`has_runner_grant` enforce ownership/grants; org membership re-checked mid-run (`_org_still_member`); model permissions/key policy/budget gates apply via shared enforcement; cross-owner/org reads 404.
- **Execution engine** (`services/agents/executor.py`):
  - Bounded loop, no orchestration framework: every transition persists `agent_runs`/`agent_steps` first so cancel, restart recovery, and approval resume re-enter from persisted state.
  - Model calls go through the **existing gateway only** (`factory.build_adapter` + `dispatch.call_endpoint` via `build_gateway_model_call`); no second provider engine. Public invoke (`POST /v1/agents/{agent_id}/invoke`) and session test invoke (`POST /api/v1/agent-runs/test`) share `_gateway_model_call`; `_start_run` failure marks run `failed` with `error_code="invocation_failed"` (DEF-QA-03).
  - Tool calls go through the injected tools registry seam (`build_executor_tool_call`), never direct HTTP/MCP.
  - Caps (`execution_limits` merged over defaults `max_iterations=10`, `max_tool_calls=10`, `max_cost_usd="1.00"`, `max_duration_s=300`; parsed/validated `parse_limits`): loop checks `caps_stop`, per-run cost rollup (`_over_cost`), open holds micros; spend gate wires `holds.acquire`; per-run budget holds mirror spend (`budget_holds.run_id`).
  - Run statuses/terminal transitions persisted; `cancel_run` sets cancelled state/flag; `recover_run` resumes/reconciles persisted state; ID/event streaming `GET /api/v1/agent-runs/{run_id}/events` emits SSE; approvals listed/decided.
  - **Idempotency**: `POST /v1/agents/{id}/invoke` accepts `Idempotency-Key`, replay lookup `(agent_id, key)` + owner scope enforcement (never cross-tenant replay); `create_run` adopts existing idempotent run; failures transition failed (except known edge: retry after model deleted resolves call before replay path — documented minor residual).
  - **Public invoke route ownership**: `POST /v1/agents/{agent_id}/invoke` is platform-origin-only (`platform-workspace:8000`); Rust edge returns 404 and no duplicate Rust implementation is planned (DEF-QA-09) because approvals/execution stay on Python platform/workspace plane.
- **Retrieval**: `services/agents/retrieval.py::resolve_agent_retrieval` resolves bound KBs and per-resource embedding pins; `distinct_pins` groups embed-once-per-pin; bindings narrow selection; prompt slot rendering via `/api/v1/prompts/agent-slots/render`.
- **Limits**: restart recovery re-enters loop but approval-resume UX re-issues calls and re-parks (documented Q1 decision: status quo; approved args not persisted). Live model/LLM provider availability credential-gated.

## Tools and MCP

- **Tables**: `tools` (owner user/org, kind HTTP/MCP/builtin, endpoint URL, method, JSON schema, risk/approval flags, credential reference, active/soft-delete), `mcp_servers` (owner, url, transport, headers/config, active), `tool_credentials` (encrypted), `tool_invocations` (tool_id, invoked_by, args_hash only (no raw args), status, output/sanitized excerpt?, latency, error code, run/step refs, created_at).
- **Modules**: `services/tools/registry.py` (`validate_args` JSON-schema-like recursive type validation, `args_hash`, `load_tool`, `requires_approval`, `default_http_transport`, credential resolution, `invoke`, `build_executor_tool_call`, `tool_definition`), `services/tools/mcp.py` (transports `MockMcpTransport`/`HttpxMcpTransport`, `discover`, `register_discovered`, `prepare_call`; accepts proper Accept header and surfaces MCP `isError` as failure), `services/tools/approvals.py` (request/decide/expire/sweep/resume; no self-approval even for platform admins), `services/tools/security.py` (egress validation/pinned DNS/redirect walking, `pre_tool_guardrails`/`post_tool_guardrails`, `sanitize_output`).
- **API**: `/api/v1/tools` POST/GET/PATCH/DELETE, `POST /{tool_id}/credential`, `POST /{tool_id}/test-invoke`, approvals approve/reject; `/api/v1/mcp-servers` CRUD; tool invocation requires ownership/org access, credential resolution, schema validation, egress allow/SSRF checks, optional approval parking in agent runs, occurrence audit.
- **Execution security**:
  - SSRF: public http(s) only; literal/resolved IP deny for loopback/private/link-local/metadata/multicast/reserved/unspecified; optional host allowlist; manual redirect walking (max 3) with per-hop validation; DNS answers pinned per request via `pinned_dns` scoped `getaddrinfo` under process lock (prevents rebinding); non-public targets denied (fallback allow in tests via injection).
  - Guardrails: pre/post hooks scan tool inputs/actions/outputs with `tool_action` category; output sanitized to 4000 chars with secret-shape redaction; args never stored raw (hash only), decision notes persist on approvals.
  - Credentials: tool credential encrypted at rest, masked in reads, resolved only at invocation for credential-bound tool, never logged.
  - Redaction/truncation errors fail closed; audit rows include invoked_by, tool id, status, latency, args_hash.

## Secrets vault

- **Tables**: `secrets` (owner user/org/agent scope, name, description, current version pointer, soft-delete), `secret_versions` (secret_id, version_no, encrypted value via KEK envelope, created_by, metadata), `secret_access_events` (secret_id, actor, purpose, request/run id, created_at; no material).
- **API**: `/api/v1/secrets` via `agents.secrets_router` (CRUD/versions/rotate/mask responses; raw value write-only, never returned), access events readable by authorized owners.
- **Behavior**: resolution only inside executor/tool invocation (`services/secrets/resolution.py`), purpose-only audit events, masking fixed `****`/last-4 style; version writes append-only; scope checks mirror agent/tool ownership (404 oracle); 404/403 rules preserved.

## Approvals

- `agent_approvals` row ties run/step/tool call; statuses pending/approved/rejected/expired; approving/rejecting requires appropriate actor (never requestor/self-approve on both run and tool approval endpoints), `decision_note` persisted; expiration sweep (`sweep_expired_approvals`) and resume semantics.
- Agent `POST /api/v1/agent-runs/approvals/{id}/approve|reject`, tools `POST /api/v1/tools/approvals/{id}/approve|reject`; parked run resumes via fresh loop re-prompt (approved call args not persisted; documented limitation).

## Tests

Backend: `test_agent_test_invoke_fix.py`, agent/executor/versioning/grant/attribution suites, approval suites (no-self-approve), tools/registry/MCP/security tests (`test_tool_dns_pinning.py`), tool guardrail/redaction tests, secrets vault tests, boundary tests. Frontend: agents/tools UI tests and e2e specs.

## Known limitations

- Approval resume re-prompts and may re-park identical calls; approved arguments are not stored (Q1 product decision documented).
- Live MCP server integration and live model inference require external services/keys; tests use mocks/fakes where blocked.
- Agent public invoke serves from platform origin only; not exposed on Rust edge.
- Per-team grant resolution historical design nuance; teams remain permission conduits only.
- Tool output truncation (4000 chars) and approval expiration windows are fixed policies; no distributed tool runner.
- Platform admin self-approval is blocked; platform admin content access remains forbidden outside org membership policies.
