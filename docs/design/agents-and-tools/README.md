# Agents, Tools, MCP, Approvals, and Secrets — Low-Level Design

## Agents and versions

- **Modules**: `api/agents/{router,service,schemas}.py` (plus `secrets_router`), `api/agent_runs/{router,service,schemas}.py`, `services/agents/{worker,runtime,executor,attribution,membership,retrieval}.py`, `services/tools/{registry,mcp,approvals,security}.py`; models `agents.py`, `tools.py`, `secrets.py`.
- **Tables**: `agents` (owner user/org, name, active published version pointer), `agent_versions` (version_no, config/model/provider/prompt/system/instructions, `execution_limits` JSONB, status draft/published/archived, publication/rollback/archive metadata), `agent_grants` (agent_id + grantee scope/permission), `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs` (plus async worker columns from `p4a_async_runtime`: Fernet `input_cipher`, `attempts`, `heartbeat_at`, `last_error`), `agent_steps`, `agent_approvals`, `tools.endpoint` (stored HTTP targets), `kb_ingest_jobs.next_attempt_at`.
- **Lifecycle endpoints**: `POST /api/v1/agents`, `GET/PATCH/DELETE`, `POST /{id}/versions`, `GET versions`, `GET version/{no}`, `POST /{id}/publish`, `POST /{id}/rollback`, `POST /{id}/archive`, grants create/list/delete, `GET /{id}/runs`, `GET /runs/{run_id}`, `GET /runs/{run_id}/steps`. Org-owned destructive mutations (create/update/delete/version/publish/rollback/archive/grants/secrets) require org root (`require_org_root`, 404 oracle) and write org audit events.
- **Attribution and authorization**: `services/agents/attribution.py` builds explicit run/step attribution (`owner_user_id`, `owner_org_id`, `initiated_by_user_id`, `api_key_id`, `conversation_id`, `trace_id`); `check_can_run`/`has_runner_grant` enforce ownership/grants; org membership re-checked mid-run; model permissions/key policy/budget gates apply via shared enforcement/canonical accounting; cross-owner/org reads 404.
- **Async execution architecture** (`services/agents/worker.py` + `runtime.py` + `executor.py`):
  - `POST /v1/agents/{agent_id}/invoke` and `POST /api/v1/agent-runs/test` authorize/validate, then `_start_run` **persists encrypted input and a `queued` run row, returning HTTP 202 truthfully**. HTTP requests never execute the loop.
  - The single platform durable worker pass `agent-runs` (`services/jobs/worker.py`) runs startup recovery (stale running → queued up to attempt cap or failed) and claims queued runs with `FOR UPDATE SKIP LOCKED` (attempts+1, heartbeat), decrypts input, and executes `executor.recover_run/run_loop`.
  - Production defaults are real seams: `default_model_call` through canonical `provider_runtime` client (unified envelope + broker credential ref; no second provider engine); `default_tool_call_builder` through the tools registry/MCP/approvals with stored HTTP tool `endpoint` (`tools.endpoint`); KB retrieval via `services/kb/runtime.py::retrieve_and_assemble_for_agent` → `services/kb/rag.py`; guardrail bindings applied; `default_memory_hook` returns refs only with scope/consent checks. Test injection seams remain for unit tests.
  - Bounded loop persists every transition to `agent_runs`/`agent_steps` so cancel, restart recovery, and approval resume re-enter from persisted state. Caps (`execution_limits` merged over defaults `max_iterations=10`, `max_tool_calls=10`, `max_cost_usd="1.00"`, `max_duration_s=300`; parsed/validated `parse_limits`): loop checks `caps_stop`, per-run cost rollup, open holds; per-run accounting uses canonical accounting.
  - Run statuses/terminal transitions persisted; `cancel_run` sets cancelled state/flag; `recover_run` resumes/reconciles persisted state; `GET /api/v1/agent-runs/{run_id}/events` emits SSE; approvals listed/decided; approval expiry handled by `approval-expiry` scheduler job + worker reclaim.
  - **Idempotency**: `POST /v1/agents/{id}/invoke` accepts `Idempotency-Key`, replay lookup `(agent_id, key)` + owner scope enforcement (never cross-tenant replay); `create_run` adopts existing idempotent run; failed start transitions failed `invocation_failed`.
  - **Public invoke route ownership**: `POST /v1/agents/{agent_id}/invoke` is platform-origin-only (`platform-workspace:8000`); Rust edge returns 404 and no duplicate Rust implementation is planned (DEF-QA-09).
- **Retrieval**: `services/agents/retrieval.py::resolve_agent_retrieval` resolves bound KBs and per-resource embedding pins; `distinct_pins` groups embed-once-per-pin; bindings narrow selection; prompt slot rendering via `/api/v1/prompts/agent-slots/render`; worker passes retrieval plan into executor.
- **Limits**: approval-resume re-issues calls and re-parks (approved args not persisted; documented Q1 decision); live provider/MCP availability credential/gating-dependent; test-invoke of approval-required tool is refused 422 with honest message (`tool requires human approval: invoke it from an agent run`).

## Tools and MCP

- **Tables**: `tools` (owner user/org, kind HTTP/MCP/builtin, endpoint URL stored on `tools.endpoint` via `p4a_async_runtime`, method, JSON schema, risk/approval flags, credential reference, active/soft-delete), `mcp_servers` (owner, url, transport, headers/config, active), `tool_credentials` (encrypted), `tool_invocations` (tool_id, invoked_by, args_hash only, status, output/sanitized excerpt, latency, error code, run/step refs, created_at).
- **Modules**: `services/tools/registry.py` (`validate_args`, `args_hash`, `load_tool`, `requires_approval`, `default_http_transport`, credential resolution, `invoke`, `build_executor_tool_call`, `tool_definition`), `services/tools/mcp.py` (transports `MockMcpTransport`/`HttpxMcpTransport`, `discover`, `register_discovered`, `prepare_call`; `LIVE_BLOCKED=True`; accepts proper Accept header and surfaces MCP `isError` as failure), `services/tools/approvals.py` (request/decide/expire/sweep/resume; no self-approval even for platform admins), `services/tools/security.py` (egress validation/pinned DNS/redirect walking, `pre_tool_guardrails`/`post_tool_guardrails`, `sanitize_output`).
- **API**: `/api/v1/tools` POST/GET/PATCH/DELETE, `POST /{tool_id}/credential`, `POST /{tool_id}/test-invoke` (approval-required tool refused 422), approvals approve/reject; `/api/v1/mcp-servers` CRUD/discover; org-root gates/audit apply to org-owned tools/servers/credential bindings; same-scope MCP binding rule (tool's MCP server must match owner scope; secret bindings same scope); assets cannot cross scopes.
- **Execution security**:
  - SSRF: public http(s) only; literal/resolved IP deny for loopback/private/link-local/CGNAT/metadata/multicast/reserved/unspecified; NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 unwrapped and validated by embedded IPv4 (public allowed; private/loopback/link-local/CGNAT/metadata rejected); optional host allowlist; manual redirect walking (max 3 hops, per-hop validation); DNS answers pinned per request via `pinned_dns` under process lock; non-public targets denied (loopback/private MCP targets SSRF-blocked; external live verification requires public HTTPS server + creds). Connect-time DNS pinning remains tools/MCP-only (provider dials validation residual).
  - Guardrails: pre/post hooks scan tool inputs/actions/outputs with `tool_action` category; output sanitized to 4000 chars with secret-shape redaction; args never stored raw (hash only), decision notes persist on approvals.
  - Credentials: tool credential encrypted at rest, masked in reads, resolved only at invocation for credential-bound tool, never logged.
  - Redaction/truncation errors fail closed; audit rows include invoked_by, tool id, status, latency, args_hash.
- **Agent invocation of tools**: production agent worker builds the real tool callback (`build_executor_tool_call` with stored endpoint) — MCP/HTTP tool calls execute through the registry with approvals, guardrails and invocation audit; approval-required calls park for human decision.

## Secrets vault

- **Tables**: `secrets` (owner user/org/agent scope, name, description, current version pointer, soft-delete), `secret_versions` (secret_id, version_no, encrypted value via KEK envelope, created_by, metadata), `secret_access_events` (secret_id, actor, purpose, request/run id, created_at; no material).
- **API**: `/api/v1/secrets` via `agents.secrets_router` (CRUD/versions/rotate/mask responses; raw value write-only, never returned), access events readable by authorized owners. Org-owned secret mutations require org root; org audit events recorded.
- **Behavior**: resolution only inside executor/tool invocation (`services/secrets/resolution.py`), purpose-only audit events, masking fixed `****`/last-4 style; version writes append-only; scope checks mirror agent/tool ownership (404 oracle); same-scope binding rule for tools/agents; credentials in provider/agent/tool responses mask values and redact URL-embedded secrets/base_url secret fragments.

## Approvals

- `agent_approvals` row ties run/step/tool call; statuses pending/approved/rejected/expired; approving/rejecting requires appropriate actor (never requestor/self-approve on both run and tool approval endpoints), `decision_note` persisted; `approval-expiry` scheduler job expires pending gates; worker resumes parked runs on approve/reject.
- Agent `POST /api/v1/agent-runs/approvals/{id}/approve|reject`, tools `POST /api/v1/tools/approvals/{id}/approve|reject`; parked run resumes via fresh loop re-prompt (approved call args not persisted; documented limitation).

## Tests

Backend: `test_agent_test_invoke_fix.py`, agent/executor/versioning/grant/attribution/worker suites, approval suites (no-self-approve/expiry/resume), tools/registry/MCP/security tests (`test_tool_dns_pinning.py`), tool guardrail/redaction tests, secrets vault tests, org-root gate tests, boundary tests. Frontend: agents/tools UI tests and e2e specs.

## Known limitations

- Approval resume re-prompts and may re-park identical calls; approved arguments are not stored (Q1 product decision documented).
- Live MCP server integration and live model inference require external services/keys; tests use mocks/fakes where blocked; MCP live verification requires public HTTPS server + creds (loopback/private SSRF-blocked).
- Agent public invoke serves from platform origin only; not exposed on Rust edge.
- Per-team grant resolution historical design nuance; teams remain permission conduits only; memory grants support direct+team with viewer read-only and explicit sensitive-consent gates.
- Tool output truncation (4000 chars) and approval expiration windows are fixed policies; no distributed tool runner; worker single-active-replica policy applies.
- Platform admin self-approval is blocked; platform admin content access remains forbidden outside org membership policies.
