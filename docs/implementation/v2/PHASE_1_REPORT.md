# Phase 1 Report — Foundation & Reliability: COMPLETE

Date: 2026-11-09. Branch `org`. Status: all 6 requirements implemented, reviewed, fixed, tested.

## Requirements

| ID | Result | Evidence |
|---|---|---|
| 1.1 Dependency boundaries | COMPLETE | Zero `tollms.api` imports under services/ (AST test `test_services_boundary.py`); neutral `services/attachments.py`, `services/provider_health.py`; 332 related tests pass |
| 1.2 Tenancy/authorization | COMPLETE (verify) | guards.py untouched; 104 scope/org/team/audit tests pass; 404-oracle preserved |
| 1.3 Prompt-log reliability | COMPLETE | Throttled warnings (counting intact), drop-not-block, idempotent UQ; 30+107 queue/log suites pass |
| 1.4 Observability | COMPLETE | `services/observability/spans.py` (Span/new_span/resolve_trace_id), wired at 3 capture sites, values byte-identical; redaction intact |
| 1.5 Capability model | COMPLETE | 4 additive AIModel flags (default False), migration `c986cb801cce` single head, `?capability=` extended, repo-derivation explicit-only; 22+68 tests pass |
| 1.6 Testing | COMPLETE | 363 passed serial (tester) + fix-agent reruns; `alembic check` clean; boundary grep clean |

## Review → fix cycle

Reviewer found H1 (MP3 magic AND), H2 (ValueError oracle break), H3 (unbounded b64 decode), M1–M5, L1–L3/L5–L6. All fixed + verified. L4 (shared scoping helper) deferred to future work.

## Known pre-existing failure (not Phase 1)

`test_guardrails_engines.py::test_laya_health_proxy_and_evaluate` — laya version-string pin (`laya-td-1.0.0` vs `laya-rules-1.0.0`), fails on pristine HEAD. Unrelated, untouched.

## Migration

`c986cb801cce_model_distinct_capabilities.py` (head): 4 bool columns + case-insensitive backfill from explicit repo statements; upgrade/downgrade round-trip clean; `alembic check` green.

## Files (Phase 1)

New: `services/attachments.py`, `services/provider_health.py`, `services/observability/spans.py`, `alembic/.../c986cb801cce...py`, `tests/test_services_boundary.py`, `tests/test_prompt_logging_spans.py`.
Modified: `services/generation.py`, `services/guardrails/llm.py`, `services/jobs/scheduler.py`, `services/gateway/attachments.py`, `services/prompt_logging/queue.py`, `services/observability/__init__.py`, `api/gateway/service.py`, `api/public_gateway/service.py`, `api/attachments/service.py`, `api/providers/service.py`, `models/registered_model.py`, `api/models/schemas.py`, `services/model_repository/lookup.py` + `mapping.py`, plus test updates.
