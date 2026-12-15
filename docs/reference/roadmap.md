# Roadmap and Status

No dates. Items are listed as implemented (verified in tree) or planned/deferred; do not document unimplemented items as available.

## Implemented (current tree)

- **Gateway/platform core**: 6 provider families, endpoint-aware adapter dispatch, untrusted Rust edge + Python fallback edge, provider runtime, platform/workspace split deployables, credential broker, spend snapshot/fallback polarity, provider-error normalization, idempotency, circuit breaker/bounded retries, SSE parity.
- **Chat & conversations**: streaming, branching message tree (regenerate/edit/select/delete retargeting), compaction, attachments, reasoning display, generation history/cancel/reattach, active-generation `200 null`, search, complete-tree public shares, exports MD/JSON/PDF and analytics CSV/XLSX/JSON.
- **Providers/models**: validation/discovery wizard, encrypted credentials, Models.dev repository sync + provider catalog, pricing/capabilities/endpoints, embedding model registry + `embd`/`tei` runtime, per-model Qdrant collections + embedding migrations.
- **Governance/tenancy**: organizations, flat teams, allow-only permission sets, invitations/approvals, org providers/keys/budgets/analytics/audit, root safeguards, admin aggregate dashboard with privacy boundary.
- **API keys/budgets**: hard budgets, rate limits, IP rules, model permissions, routing selector/decisions, budget pools/holds/events, usage rollups.
- **Auth/security**: email/password + Google OAuth, verification/age gates, signup anti-enumeration generic response, session hardening (rotation/reuse/caps/lifetime), reset, account deletion grace/purge, security audit/KEK status, SSRF egress validation, privacy/retention controls.
- **KB/RAG**: native text + local PaddleOCR extraction, chunk strategies/provenance, pinned-model embedding, PG-first retrieval/authz, purge sweeper, retrieval/OCR/embedding evals, memory facts.
- **Agents/tools**: versions/publish/rollback/grants/bindings, persisted bounded executor, public invoke (platform-origin), session test invoke, approvals, tools/MCP registry with egress guard/DNS pinning/guardrails/audit, secrets vault.
- **Guardrails/evals/prompts/tracing**: deterministic + remote evaluators, policy resolution/enforcement/triggers/notifications/templates, prompt template management, eval framework, refs-only spans/traces, prompt logging/scores.
- **Ops/QA**: compose topology with healthchecks/caps/network isolation, fail-closed prod boot gates, one-shot migrate, single Alembic head, CI/security workflows, manual QA baseline + remediation (all 11 DEF-QA fixed; archived evidence).

## Planned / deferred (not implemented)

- **Production deployment**: production images/targets, TLS/reverse proxy, external secrets, automated off-host backups + restore drill, OTel/collector/metrics/dashboards/alerting, capacity/load validation, readiness gate ratification, cutover authorization.
- **Billing**: plans/subscriptions/invoicing/cost centers on top of usage rollups.
- **Key routing additions**: virtual-key fallback chains (routing selector/config exists for per-key strategies/override/decisions), additional routing policy sophistication.
- **Rust edge**: media endpoints (images/videos) remain Python-only/422 by design; no plan for agent invoke duplication; local guardrail policy resolution staged (seam live).
- **Observability**: cross-plane trace stitching, richer span/tool persistence/tree views, tags/datasets/experiments/judges (Langfuse parity intentionally not targeted), alert wiring, admin audit table.
- **Platform hardening**: MFA/TOTP/passkeys, pre-auth `/v1` IP flood guard, DNS pinning for all provider dials, KEK rotation production execution with signed approvals, purge ledger-gap verification/closure, per-service `.env` scoping, dependency/base image digest pinning and lock audits, schema-per-service split plan (deferred).
- **UX/features**: background export job queue, per-message share links, MaxMind GeoIP enrichment (hook exists), GPU inference profile/compose config, multi-replica scheduler leader election, live-provider/OAuth/SMTP production validation.
- **Agents**: approval-resume argument persistence design (Q1 status-quo decision); durable eval-run worker scheduling; tool approval advanced policies.
- **Vision**: ToLLma as control plane for model + agent consumption with governance, routing/cost optimization, observability — concrete scope decided only from shipped feedback; nothing here is committed.

## History

Historical phase/migration/audit records are preserved under [`../archive/`](../archive/README.md) and are non-authoritative.
