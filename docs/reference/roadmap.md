# Roadmap and Status

No dates. Items are listed as implemented (verified in tree) or planned/deferred; do not document unimplemented items as available.

## Implemented (current tree)

- **Gateway/platform core**: 6 provider families, endpoint-aware dispatch; Rust public LLM edge (media 422); platform-owned in-app streaming/public media/attachments/pickers; canonical provider-runtime for all 10 endpoints with runtime-owned retries/breaker + probe; canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`, transactional reserve/finalize/refund/snapshot, legacy projections/outbox); exact internal service-identity allowlists + service JWT binding; provider-error normalization; idempotency; SSE parity; per-principal 20/60s fail-closed rate limits.
- **Chat & conversations**: streaming, branching message tree (regenerate/edit/select/delete retargeting), compaction, attachments, reasoning display, generation history/cancel/reattach, active-generation `200 null`, search, complete-tree public shares, exports MD/JSON/PDF and analytics CSV/XLSX/JSON.
- **Providers/models**: validation/discovery wizard, encrypted credentials, Models.dev repository sync + provider catalog, pricing/capabilities/endpoints, embedding model registry + `embd`/`tei` runtime, per-model Qdrant collections + embedding migrations.
- **Governance/tenancy**: organizations, flat teams, allow-only permission sets, invitations/approvals, org providers/keys/budgets/analytics/audit, root safeguards, admin aggregate dashboard with privacy boundary.
- **API keys/budgets**: hard budgets, rate limits, IP rules, model permissions, routing selector/decisions, budget pools/holds/events, usage rollups.
- **Auth/security**: email/password + Google OAuth, verification/age gates, signup anti-enumeration generic response, session hardening (rotation/reuse/caps/lifetime), reset, account deletion grace/purge, security audit/KEK status, SSRF egress validation, privacy/retention controls.
- **KB/RAG**: native text + local PaddleOCR extraction, chunk strategies/provenance, pinned-model embedding, KB dual-write per-model embeddings, durable embedding-migration backfill worker, PG-first retrieval/authz, RAG wired into agent runs, purge sweeper, retrieval/OCR/embedding evals through 9-target worker, memory facts with Qdrant vector worker/recall + lexical fallback + reembed/rollback.
- **Agents/tools**: versions/publish/rollback/grants/bindings, truthful async 202 queued runs + single durable worker (reclaim/encrypt input), real tool/KB/memory/guardrail defaults, public invoke (platform-origin), session test invoke, approvals expiry/resume, tools/MCP registry with stored HTTP endpoint/egress guard/DNS pinning/guardrails/audit, secrets vault, org-root gates + org audit.
- **Guardrails/evals/prompts/tracing**: deterministic + remote evaluators (Laya real /ready, JEV numeric/DNS SSRF, moderation), timeout precedence, policy resolution/enforcement/triggers/notifications/templates, agent bindings, prompt template management, durable eval worker executing all 9 targets, refs-only spans/traces, synchronous fail-open prompt logging/scores.
- **Ops/QA**: 12 Compose service definitions (11 long-running + one-shot migrate), healthchecks/caps/network isolation, fail-closed prod boot gates, single Alembic head `p4a_async_runtime` (101 tables), CI/security workflows, manual QA baseline + remediation (all 11 DEF-QA fixed; archived evidence), single durable worker + per-job-locked scheduler maintenance jobs, durable outbox table (relay/stream removed).

## Planned / deferred (not implemented)

- **Production deployment**: production images/targets, TLS/reverse proxy, external secrets, automated off-host backups + restore drill, OTel/collector/metrics/dashboards/alerting, capacity/load validation, readiness gate ratification, cutover authorization.
- **Billing**: plans/subscriptions/invoicing/cost centers on top of usage rollups.
- **Key routing additions**: virtual-key fallback chains (routing selector/config exists for per-key strategies/override/decisions), additional routing policy sophistication.
- **Rust edge**: media endpoints (images/videos) remain platform-only/422 by design; no plan for agent invoke duplication; local guardrail policy resolution staged (remote seam live).
- **Dual public edge consolidation (follow-up)**: unify or parity-lock API-key admission/policy, guardrail hooks, idempotency, operational-limit, prompt-log, and error-normalization behavior across the Rust public LLM chat edge (`gateway :8101`) and the platform public media API edge (`platform-workspace :8000`); define explicit shared parity contract-test ownership (per-edge test suites exist today; no shared cross-edge contract suite/engine). Policy-drift risk is a documented architectural limitation.
- **Observability**: cross-plane trace stitching, richer span/tool persistence/tree views, tags/datasets/experiments/judges (Langfuse parity intentionally not targeted), alert wiring, admin audit table, outbox consumer beyond the implemented 180-day retention hard-purge (durable audit/idempotency table exists; relay/stream removed; no in-repo consumer today).
- **Platform hardening**: MFA/TOTP/passkeys, pre-auth `/v1` IP flood guard, DNS pinning for all provider dials, mTLS/internal certificate narrowing, KEK rotation production execution with signed approvals, purge ledger-gap verification/closure, per-service `.env` scoping, dependency/base image digest pinning and lock audits, schema-per-service split plan (deferred), maintenance-window operational plan for canonical-accounting migration, legacy compatibility seam/contract-fixture cleanup.
- **UX/features**: background export job queue, per-message share links, MaxMind GeoIP enrichment (hook exists), GPU inference profile/compose config, multi-replica scheduler/worker leader election and shared streaming state, live-provider/OAuth/SMTP/models.dev/HF/Paddle/JEV/moderation validation, external MCP live verification (requires public HTTPS + creds).
- **Agents**: approval-resume argument persistence design (Q1 status-quo decision); tool approval advanced policies.
- **Vision**: ToLLma as control plane for model + agent consumption with governance, routing/cost optimization, observability — concrete scope decided only from shipped feedback; nothing here is committed.

## History

Historical phase/migration/audit records are preserved under [`../archive/`](../archive/README.md) and are non-authoritative.
