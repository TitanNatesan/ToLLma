# Guardrails — Low-Level Design

## Components and storage

- **Modules**: `services/guardrails/deterministic.py` (scans + structure validation + text redaction), `evaluation.py` (orchestrator + verdicts), `resolution.py` (applicable policy resolution), `enforcement.py` (pre/post hooks + sync bridge), `laya.py` (Laya evaluator client), `llm.py` (LLM judge provider path), `openai_moderation.py`, `jev.py`, `notify.py`; API `api/guardrails/{router,service,schemas}.py`; internal eval seam `api/evals/internal.py` (`POST /internal/v1/guardrail-eval`).
- **Tables**: `guardrail_policies` (owner user/org, name, description, severity, enforcement `monitor|warn|block`, stage `pre|post|both`, delivery_mode `stream|buffer_then_inspect`, failure_action `allow|block` default `allow`, categories selection, timeout `evaluator_timeout_ms` default 5000, is_enabled, is_template, log_triggers, notification config), `guardrail_rules`, `guardrail_evaluator_configs` (evaluator_type deterministic/laya/llm/openai_moderation/jev, encrypted config, thresholds), `guardrail_assignments` (scope `global|provider|model|key`, provider/model/api_key ids, applies_internal/applies_external flags), `guardrail_triggers` (policy/rule/evaluator type, action allowed/warned/blocked/fallback_continued, verdict, confidence, categories, redacted excerpt ≤2000/500 chars, latency_ms, request_id/generation_id/trace, immutable).

## Policy resolution (`resolution.py`)

- Workspace scope: personal (`user_id` + `org_id IS NULL`) or org (`org_id`); caller must be ACTIVE org member for org scope else no org policies.
- Applicable policies = enabled live non-template policies in workspace with matching assignments:
  - assignment scope `global` applies to all calls;
  - `provider` applies when provider_id matches (and model_id if set);
  - `model` matches model_id;
  - `key` matches api_key_id exactly;
  - `boolean` source filters `applies_internal` / `applies_external` based on `source` (`internal` vs `external`).
- Workspace-global coverage rule (`workspace_global_enforced`): an enabled live policy with zero live assignments or any global-scope assignment enforces every call and **locks** key detachment (`resolve_key_guardrail_state` returns `(effective=True, locked=True)`); otherwise key-scoped assignments decide (`locked=False`).
- **Org mandatory-wins**: a block from any applicable blocking policy cannot be overridden by allow from another; deciding policy is highest severity among blocking policies.
- Team membership never influences guardrail resolution (no team layer).

## Evaluation order (`evaluation.py`)

1. Recursion guard: `ctx.skip_guardrails` immediate allow.
2. Deterministic scans always run (cheap, sync): `scan_secrets`, `scan_pii`, `scan_prompt_injection`, `scan_unsafe_output`, and `scan_tool_action` (action corpus only: user content + tool invocation names/inputs; capability definitions do not trigger tool_action); structure findings (`validate_structure` / JSON schema for structured-output policies). Category selection narrows findings when policy selects categories.
3. Non-LLM evaluator configs run with **timeout precedence: per-evaluator config > policy `evaluator_timeout_ms` (default 5000) > Laya `LAYA_TIMEOUT_MS`/default**: `laya` (HTTP), `openai_moderation`, `jev`; category isolation drops out-of-scope matches (rule-less policy keeps match-all). An evaluator failure logs and follows `failure_action` (`allow` → degrade; `block` → positive/block with `failure_kind` recorded).
4. Optional LLM escalation when a policy requires operation `escalate` or combined confidence below threshold; uses `llm.py` provider/model with caller visibility checks, decrypted credentials in memory; recursion guarded.
5. Verdict: worst level wins (`allow` < `warn` < `block`), confidence min; categories deduped; reasons redacted/capped; `effective_action` floors per enforcement: `monitor` = log-only, `warn` = warned, `block` = blocked; deterministic positive + enforcement decides floor.

## Enforcement (`enforcement.py`)

- `check_pre` (pre-policy gate before provider I/O/row creation): truncates text to `MAX_INPUT_CHARS` (32 KiB); resolves applicable policies allowing pre stage; evaluates each; writes trigger/notifications per action; blocking verdict raises `ForbiddenError("guardrail_blocked: <policy>: <first_category>")` with category-only message (never echoes reason/prompt/secrets); warns return notice string logged (no response schema metadata). Org mandatory-wins severity ranking selects deciding policy.
- `record_post` (output audit, terminal/cancel branches): never raises; evaluates post-stage policies; `allow_block` true only for non-stream `buffer_then_inspect` callers who can withhold output; streaming always delivers, blocked post verdict is recorded as `blocked` audit and notified (never silently downgraded); never touches Valkey usage counters; emits `gateway.guardrail{action}` event; writes trigger rows when policy `log_triggers`.
- Sync bridge (`check_pre_sync`/`record_post_sync`): runs async evaluation on isolated thread/event loop with 12s timeout (`services/guardrails/enforcement.py`); bridge death/timeouts fail closed **only** when an applied blocking pre policy has `failure_action == block` (raises `ServiceUnavailable`/deny); otherwise fail open with `bridge_timeout` trigger and warning metric/event.
- Excerpts: input/output excerpt capped 2000 chars then `deterministic.redact_text` (secret shapes scrubbed, cap 500); reasons capped; triggers immutable.
- Notifications (`notify.py`): throttled trigger notifications to org/policy recipients, recovery notifications, email through central router; dedupe bucket policy.

## Remote evaluators

- **Laya**: `laya.py` calls Laya `/evaluate` with `LAYA_URL`/`LAYA_TIMEOUT_MS` (default 5000ms; timeout precedence per-evaluator > policy > setting/default), health cached 30s with semaphore limiting; response mapping categories/verdict/confidence/reason; unknown/invalid structure treated as unevaluated, failure never becomes allow silently (policy failure_action decides). Laya `/ready` is real readiness (200 loaded+warmed, 503 unloaded/failed); `/health` also 503 when unloaded.
- **OpenAI moderation**: credentials validation and evaluate call to moderation endpoint, category mapping with policy thresholds; encrypted evaluator credentials.
- **JEV**: configured endpoint validation with numeric/DNS SSRF checks blocking localhost/private/reserved before attaching bearer API key (no auth leak); NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 addresses are unwrapped and validated by embedded IPv4 (public allowed; private/loopback/link-local/CGNAT/metadata rejected); evaluation call.
- **LLM judge**: provider/model resolution scoped to caller-visible providers/models, credentials decrypted in memory, prompt template requires strict one-line verdict JSON; invalid/unparseable/non-object/missing-or-invalid verdict/confidence out of range raises `GuardrailEvaluationError` so the orchestrator's `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide — never a fabricated allow verdict; `llm_user_id` passed for visibility.

## Gateway integration and API

- Platform in-app chat/streaming/media paths (`api/gateway`, `api/public_gateway`, `services/generation`) call `check_pre_sync` before rows/provider I/O and `record_post_sync` on terminal/cancel paths; streaming limitation documented (post cannot withhold). Agent runs apply guardrail bindings.
- Rust edge runs deterministic scans natively (`guardrails.rs`) and calls platform `POST /internal/v1/guardrail-eval` for policies; local `PolicySource::policies()` is staged empty, so remote seam is the live path. Remote failures remain fail-open unless an applied blocking pre policy demands block. The Rust public LLM chat edge and platform public media API edge invoke guardrails through separate pipelines (Rust remote seam vs Python in-process/sync bridge with shared policy resolution); policy/guardrail parity across the two public edges is a tracked dual-edge drift risk (`../../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §14.1).
- Management API `/api/v1/guardrails`: CRUD policies, templates list/from-template, clone, enable/disable, test, triggers list/detail, effective summary, evaluators list/create/update/revalidate/delete, health/laya, credentials/validate. Org policy writes require org root/appropriate org permissions with org audit events; policy/trigger reads scope-pinned 404-oracle.

## Tests

Backend: guardrail engine tests (`test_guardrails_engines.py`, deterministic scans, laya health/evaluate, policy resolution/enforcement), trigger/notification tests, gateway guardrail seam tests, runtime guardrail contract tests; Rust `guardrails.rs` unit + differential vectors; frontend guardrail UI tests (+e2e).

## Known limitations / accepted residuals

- Streaming post-policy blocks cannot withhold already-delivered output; they are recorded/notified as blocked audit only.
- Guardrail outage can silently disable safety for `failure_action=allow` policies (fail-open availability trade-off; warnings logged, no alert metric configured).
- Laya held-out accuracy is modest (~0.76 upstream reported); validate policies before blocking production traffic.
- Rust local policy resolution is staged (`policies()` empty); live configured policies go through the remote seam. JEV/OpenAI moderation/Laya live external calls are credential/config-gated and not live-exercised in local docs.
- Excerpts/metadata persist per retention; no full content recovery from triggers.
- Organization mandatory-wins overrides allow verdicts; team-scoped guardrails are intentionally unsupported.
