# Feature Parity Report — FINAL-02 (F-01…F-37)

Source: `docs/migration/audit/EXISTING_FEATURE_AND_TEST_INVENTORY.md`. Method: `git diff org rust-dev` per implementation path + new-contract test suites. Result codes: **PARITY** (unchanged behavior, same tests green) · **PARITY-STAGED** (Python path parity; Rust/HTTP cutover item recorded, same-process covers now).

No feature was removed. No public behavior was changed. The only behavioral deltas are the five staged items listed at the end.

## Request planes

| ID | Feature | org result | rust-dev result | Evidence |
|---|---|---|---|---|
| F-01 | Public API-key gateway `/v1/*` | baseline | PARITY | `api/public_gateway/service.py` diff = seam-only (s2/s4 client delegation); `public_gateway/test_*` (7 files) untouched, green in 2129-pass run |
| F-02 | Session gateway `/api/v1/gateway` + `/api/v1/chat` | baseline | PARITY | `api/gateway/service.py` diff = seam-only; `test_gateway`, `test_chat_keys*`, `test_concurrent_branch_regeneration` untouched, green |
| F-03 | SSE streaming + reattach + cancel + PersistPort | baseline | PARITY | `services/generation.py` diff adds `PersistPort`/`DbPersistPort` (verbatim ORM writes); `test_generations`, `test_streaming_*` green |
| F-04 | `UnifiedRequest` pipeline | baseline | PARITY | translators/resolution/factory/dispatch untouched (no diff); `test_translation`, `test_endpoints`, `test_sdk_compat` green |

## Providers and models

| ID | Feature | org result | rust-dev result | Evidence |
|---|---|---|---|---|
| F-05 | Provider CRUD, Fernet encrypt | baseline | PARITY | `api/providers/service.py` untouched; `test_providers`, `test_provider_lifecycle`, `test_wizard` green |
| F-06 | Validate/discover/draft-validate | baseline | PARITY | mapping untouched; `test_discovery`, `test_validation_matrix`, `test_provider_catalog` green |
| F-07 | 5 adapter families + usage extraction + tools | baseline | PARITY | adapters untouched (verbatim); `test_openai_*`, `test_anthropic_*`, `test_bedrock*`, `test_caching*`, `test_cross_reasoning_provider` green; S2 boundary adds `s2_contract/test_invoke_contract.py` (16 tests) + `test_probe_contract.py` (7 tests) |
| F-08 | Registered-model registry + allow-list sync | baseline | PARITY | `api/models/*` untouched; `test_org_models`, `test_org_provider_models` green |
| F-09 | Model-repository sync + lookup | baseline | PARITY | lookup callers route via `s4_client.find_model_entry` (same-process fallback = verbatim `find_for_model`); `test_model_repository`, `test_model_canonical_catalog`, `test_intelligence` green |

## Money and safety

| ID | Feature | org result | rust-dev result | Evidence |
|---|---|---|---|---|
| F-10 | Costing (Decimal, repo-wins-per-field) | baseline | PARITY | `costing.py` untouched; `test_intelligence`, `test_cost_estimator` green; Rust `costing.rs` verified by `costing_oracle.rs` + `vectors/costing.json` differential |
| F-11 | Rate limits (fail-open) | baseline | PARITY | `limits.py` untouched; `test_audit_ratelimit`, `public_gateway/test_limits` green; Rust `limits.rs` ported (B-series review) |
| F-12 | Key policy (owner→expiry→IP→allow-list→spend→pools→Valkey; 404-oracle) | baseline | PARITY | `key_policy.py` diff = `check_pools` via `s3_client` (same-process fallback = verbatim `check_pools`, fail-open preserved); `test_chat_keys*`, `test_audit_keys_ip`, `test_routing_budgets_p2` green; B2 fix = 403 key states verbatim |
| F-13 | Breaker + retry + idempotency | baseline | PARITY | `reliability/*` untouched; `test_reliability_p2b`, `test_idempotency_scoped_p1` green; Rust `breaker.rs`/`idempotency.rs` (B1 hash-keyed cache, B4 full-shape fingerprint + CPython-canonical) |
| F-14 | Dual ledgers + hourly rollup | baseline | PARITY | ledger engines untouched; `test_streaming_usage`, `test_request_logs`, `test_analytics_consistency` green; B3 = ledger non-2xx fail-closed |
| F-15 | Budgets: pools, holds (acquire/settle/refund/expire) | baseline | PARITY | `budgets/pools.py` diff = additive `spend_snapshot_micros` (same dual-ledger SUM + OPEN-holds math, fail-open); settle/refund once-semantics + outbox; `test_routing_budgets_p2` green; `s1_outbox/test_outbox.py` (8 tests) |
| F-16 | Guardrails + Laya/LLM/moderation/JEV | baseline | PARITY | `guardrails/*` untouched; `test_guardrails_*` (10), `test_audit_guardrails` green; Rust `guardrails.rs` (M3/M4 parity, 689 lines, `vectors/guardrails.json`) |

## Workspace and intelligence (F-17…F-27)

All **PARITY**: `api/conversations|messages|attachments|shares|exports|search|kb|embedding_*|memory|agents|agent_runs|tools|prompt_logging|prompts|traces|scores|evals|benchmarks` — zero diffs outside the two seamed `service.py` files and new `internal.py` readers. Evidence: `test_conversation_tree*`, `test_message_history`, `test_cross_branch_compact`, `test_compaction*` (3), `test_summarizer_isolation`, `test_attachments`, `test_shares`, `test_exports`, `test_search`, `test_kb_*` (4), `test_rag_local_pipeline`, `test_embedding_*` (3), `test_embd_contract_drift`, `test_memory_p6`, `test_agents_phase5`, `test_agent_runs_p5b`, `test_tools_p5c`, `test_tool_dns_pinning`, `test_prompt_logging*` (9), `test_prompts_*` (2), `test_tracing_p6`, `test_evals_*` (2), `test_benchmark_runs` — all green in the 2129-pass Stage-1 run. S3 ownership ratchet: `s1_boundary/test_s3_ownership.py` (3 tests) + `test_s3_internal.py` (8 tests). Credential broker: `s2_contract/test_credential_broker.py` (13 tests: mint, redeem-once, double-redeem-404, TTL expiry, unreachable-fail-closed).

## Platform (F-28…F-33)

All **PARITY**: auth/session/passwords, orgs/RBAC/teams/invites, API keys, admin, analytics, settings/privacy/legal/governance/incidents — `core/` diff is empty, these `api/*` trees have no diff. Evidence: `test_auth`, `test_session_hardening`, `test_password_reset`, `test_email_verification`, `test_organizations`, `test_org_phase_b`, `test_teams`, `test_scope_isolation`, `keys/test_api_keys`, `test_key_usage_stamps`, `test_primary_default_lifecycle`, `admin/test_admin_*` (6), `test_analytics*` (4), `analytics_api/test_analytics_api`, `test_privacy_*` (4), `test_legal_age`, `test_governance_*` (2), `test_incidents_*` (2) — green.

## Cross-cutting (F-34…F-37)

| ID | Feature | org result | rust-dev result | Evidence |
|---|---|---|---|---|
| F-34 | Background jobs + promptlog queue | baseline | PARITY | schedulers moved verbatim into platform_app; `test_retention_sweeps_p1`, `test_evals_worker_p1`, `test_prompt_logging_queue` green |
| F-35 | Sidecars embd/:8002, ocr/:8003, laya/:8001 | baseline | PARITY | sidecar trees untouched (no diff); `test_embd_*`, `test_ocr_*`, `test_rag_local_*` unchanged |
| F-36 | Auth rate limiting + session hardening | baseline | PARITY | `core/` empty diff; `test_phase2_security`, `test_p25_full_security` green (183/183 security suites) |
| F-37 | Media pipeline (images/video/audio) | baseline | PARITY-STAGED | Python media path unchanged (`_MediaGenerationAdapter` now calls `s2_client.call_endpoint`, same-process verbatim); **Rust returns 422** for `/v1/images/*`, `/v1/videos` (`routes.rs:1187,1204-1206`, chat-first scope) |

## Staged deltas (explicit, not regressions)

1. **`policies()` empty (Rust)** — `live.rs:443-445` returns `vec![]`; `main.rs:32-35` logs the staging warning. Pending S4 `guardrail-eval` wiring (m7). Mock `providers.rs:338` carries policies for tests; deterministic evaluation itself is parity (M3/M4).
2. **Capability-gated paths staged (Rust)** — model-entry/caching/media gates resolve via the `ModelCatalog` port with best-effort HTTP fallback (`live.rs:313-319`); full S4 wiring is a cutover item.
3. **Images/video 422 (Rust)** — `routes.rs:10,1187`; Python edge unchanged and stays the serving path.
4. **HTTP redeem route staged (Python)** — broker mint live (`keys/internal.py:290`); redeem executes same-process (`credentials.py:120-125`); `REDEEM_PATH = "/internal/v1/credential/redeem"` HTTP cutover pending (`credentials.py:170`). Covered by 13 broker tests.
5. **Relay undeployed** — `services/outbox/relay.py` implemented + tested, deployment as sidecar/job is a cutover item (completion report §Known-issues-4).
