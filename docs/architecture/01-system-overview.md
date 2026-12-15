# 01 — System Overview

## Purpose and scope

**ToLLma** ("Toll to your Large Language Models & Agents") is a self-hosted AI gateway, provider/model management plane, Chat workspace, and governance/observability platform. It fronts multiple LLM provider families behind OpenAI-compatible, Anthropic-compatible, and Responses API surfaces, meters usage with hard budgets, and supplies a multi-tenant workspace with organizations, teams, permission sets, API keys, knowledge bases, agents, tools, and guardrails.

This document defines what is implemented, the design principles the implementation follows, and the repository's code map. Detailed subsystem behavior is in the sibling architecture documents and `docs/design/`.

## Capability status (implemented)

| Area | Implemented behavior | Primary owner |
|---|---|---|
| Public edge | Rust gateway `gateway` (`:8101`) serving `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat` (non-stream JSON); images/video routes return 422 by design on the Rust edge. Python fallback edge `gateway-python-legacy` (`:8103`) retains full `/v1/*` media and in-app streaming/cancel/reattach surface. | `rust/gateway/`, `backend/apps/gateway_app/` |
| Provider runtime | Internal provider execution (`POST /internal/v1/invoke`, `/internal/v1/probe`) for six provider families: `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM` (OpenAI-compatible). Streaming SSE, non-stream JSON, embeddings, media endpoints. | `backend/apps/runtime_app/`, `backend/src/tollms/services/adapters/` |
| Platform & workspace | Auth/sessions/OAuth, organizations/teams/permission sets, API keys, budget pools/holds, providers/models, Models.dev model repository, conversations/messages (branching, compaction), attachments, shares, exports, search, prompt logging, scores, traces, analytics, admin dashboard, governance/legal/privacy/security/compliance intake, KB/RAG, agents/runs/approvals, tools/MCP, memory, prompts, evals, benchmarks, notifications. | `backend/src/tollms/api/**`, `backend/src/tollms/services/**` |
| Data plane | PostgreSQL 17 (100 tables, single Alembic head `sec05_kek_status_index`), Valkey 8 (sessions, caches, limits, locks, idempotency, stream), Qdrant 1.12.4 (per-model vector collections), local filesystem storage for uploads/KB blobs. | `backend/src/tollms/models/`, `services/cache/`, `services/kb/qdrant_store.py` |
| Inference sidecars | `embd` model-agnostic embedding service (default `BAAI/bge-small-en-v1.5`, 384d; optional TEI sidecar for BERT-compatible models), `ocr` local PaddleOCR PP-OCRv5 mobile extraction, `laya` guardrail evaluator checkpoint. Internal-only on `ml` network. | `embd/`, `ocr/`, `laya/`, `tei` image |
| Frontend | Next.js 16.5.1 App Router UI covering chat, providers, keys, analytics, organizations/teams, knowledge bases, agents/tools, prompts, evals, guardrails, memory, traces, prompt logs, admin, settings, legal/trust pages. | `frontend/src/` |
| Ops & security | Fail-closed prod boot gates, service-identity JWT/shared token, KEK envelope encryption with rotation runbook, SSRF egress validation (providers/tools), security headers, CSRF, security audit log, structured events, outbox, background schedulers/workers. | `backend/src/tollms/core/`, `api/middleware.py`, `services/jobs/`, `services/outbox/` |

## Not implemented / blocked / proposal-only

- **Production deployment** does not exist in this repository. Compose is dev-grade (loopback-bound ports, dev images/servers, no TLS/reverse proxy, no external secret store, no centralized log/metric collector). Production cutover is **not authorized**; see [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).
- **Rust edge media**: images/video endpoints return `422 not_implemented`; Python handlers remain on `gateway-python-legacy`. No Rust implementation is planned for `/v1/agents/{id}/invoke` (platform-origin only).
- **External credentials required**: real provider traffic, Google OAuth, SMTP delivery, and gated Hugging Face model downloads require operator-supplied credentials and are not exercised in default local setup.
- **Proposal/design records superseded**: ADR-11 (credential broker) is implemented via `POST /internal/v1/credential/mint|resolve|redeem` and `CredentialProviderRouter`; ADR-12 generation lifecycle remains partially proposal-only (row creation/ownership still Python-side). Historical docs are in `docs/archive/`.
- **Deferred product items**: billing/subscriptions/invoicing, per-message share links, background export queue, MaxMind GeoIP enrichment (hook exists via `GEOIP_DB_PATH`), multi-replica scheduler leader election (single-active lock model), GPU inference configuration, schema-per-service split (plan-only in archive).

## Design principles

1. **One writer per table (Owner-XOR).** `platform-workspace` owns PostgreSQL persistence; Rust gateway holds no DB engine and talks to internal HTTP seams; provider-runtime has no persistent writes and resolves credentials via the platform broker.
2. **Secrets never cross seams.** Provider credentials are Fernet-encrypted with versioned KEKs; the gateway/runtime exchange short-lived single-use opaque references (`vault:s3-cred:*`) and never receive or log secret material outside the server-side redemption path.
3. **Single-active background workers.** Schedulers, outbox relay, KB ingest, and KB sweepers run in `platform-workspace` under Valkey locks; `gateway-python-legacy` (not Rust) owns the stale-generation restart sweep; `provider-runtime` is worker-free.
4. **Contract-first cross-service boundaries.** Internal routes are versioned `/internal/v1/*`; JSON schemas and fixtures live in `docs/migration/contracts/`; fields are additive-only within v1.
5. **Fail-closed money and security, fail-open telemetry.** Budget/ledger/idempotency accounting and authorization fail closed; rate windows and metrics/logging degrade without denying service where documented. Guardrail evaluation outage follows each policy's `failure_action`.
6. **Behavioral parity across languages.** Rust edge ports Python gateway behavior and is validated by differential fixtures/vectors (`rust/gateway/tests/`); Python remains the behavioral oracle where they differ unless an approved decision says otherwise.
7. **No new service without a demonstrated gap.** Services are `gateway`, `gateway-python-legacy`, `provider-runtime`, `platform-workspace`, plus data stores and ML sidecars. `migrate` is a one-shot job; `frontend` is a compose UI (day-to-day development may run host `next dev`).

## Repository layout

| Path | Contents |
|---|---|
| `rust/gateway/` | Rust Axum edge gateway crate (`frontend/src/`, `backend/tests/`, `rust/gateway/tests/vectors/`, `Dockerfile`) |
| `backend/apps/` | Deployable ASGI entrypoints: `platform_app`, `gateway_app`, `runtime_app` |
| `backend/src/tollms/` | Layered Python application: `api/` (routers + feature services), `services/` (engines), `models/` (ORM), `core/` (config/security/deps/exceptions/egress), `db/` (sessions) |
| `backend/alembic/` | Single linear Alembic chain (21 revisions), head `sec05_kek_status_index` |
| `backend/tests/` | Pytest suites including `runtime_contract/`, `public_gateway/`, `gateway_seams/`, `s1_verify_*`, boundary, admin, security, data integrity |
| `frontend/` | Next.js App Router UI; `src/app`, `src/components`, `src/hooks`, `src/services`, `src/store`, `src/lib`, `src/types`; Vitest + Playwright |
| `embd/`, `ocr/`, `laya/` | Internal inference sidecars with their own tests and READMEs |
| `landing/` | Static marketing site (GitHub Pages; no backend calls) |
| `docs/` | This documentation system (`docs/legal/`, `docs/compliance/`, `docs/opensource/` retained in place; historical material under `docs/archive/`) |
| `.opencode/`, `.agents/skills/` | Active project workflow rules, agents, commands, and skills (preserved; not product documentation) |
| `docs/migration/contracts/` | Active internal-contract JSON schemas and fixtures consumed by tests |
| `docker-compose.yml`, `.env.example` | Dev-grade compose topology and documented environment surface |

## System status snapshot

- Current branch baseline: `rust-dev` at `b61d39a` plus pending remediation changes documented in [`../DOCUMENTATION_GOVERNANCE_REPORT.md`](../DOCUMENTATION_GOVERNANCE_REPORT.md).
- Local manual QA remediation (2026-12-15): all 11 defects `DEF-QA-01`…`DEF-QA-11` are resolved; audit evidence is preserved under `docs/archive/quality/manual-qa/`. See [`12-observability-and-reliability.md`](12-observability-and-reliability.md#manual-qa-remediation-status).
- Production readiness: not authorized; open requirements are tracked as operational gaps in [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).
