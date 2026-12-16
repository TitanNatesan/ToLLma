# ToLLma

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **Toll to your Large Language Models & Agents**

**The Open Source AI Gateway for Models and Agents.** ToLLma is a self-hosted gateway, provider/model management plane, chat workspace, and governance/observability platform. Register providers once, manage models with Models.dev-backed metadata, serve OpenAI/Anthropic-compatible APIs with hard budgets and analytics, and operate multi-tenant workspaces with knowledge bases, agents, tools, and guardrails.

## Capabilities

| Area | What is implemented |
|---|---|
| Public API edges (dual split) | **Public LLM chat edge:** Rust `gateway` (`:8101`) is the authoritative public LLM chat ingress serving OpenAI Chat Completions (JSON + SSE), Responses, Anthropic Messages, `/v1/models`, `/v1/me`; media routes return 422 by design. **Public media API edge:** `platform-workspace` (`:8000`) is authoritative for `/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` with its own API-key policy/guardrail/idempotency/accounting pipeline sharing canonical `provider-runtime` execution and PostgreSQL accounting; it also serves in-app streaming/cancel/reattach/status, attachments, chat pickers, and platform-origin agent public invoke (queued 202). No Python public LLM chat gateway exists; the retired Python legacy edge (`gateway-python-legacy :8103`) is removed. Cross-edge policy drift is a tracked limitation/roadmap item. |
| Providers & models | Six provider families (`OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`); canonical `provider-runtime` executes all 10 adapter endpoints (chat/responses/messages/converse, embeddings, images/generations+edits, audio/transcriptions+speech, video/generations) and probe with runtime-owned retries/breaker; validation/discovery wizard, encrypted credentials (KEK envelopes), endpoint-aware routing, Models.dev-only model repository sync, embedding model registry (local embd or external BYOK via runtime). |
| Chat workspace | Streaming chat via platform `:8000` and `provider-runtime`, branching message tree (regenerate/edit/select), compaction, attachments, reasoning display, full-text search, complete-tree public shares, MD/JSON/PDF exports. |
| API keys & budgets | `tma_sk_live_*` keys (hash-only at rest, shown once) with hard caps/pools enforced by canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`), operational rate limits, IP allow/deny, per-model permissions, routing strategies/decisions, analytics; per-principal 20/60s fail-closed limits on mutating/high-risk routes. |
| Governance | Organizations, flat teams, allow-only permission sets, invitations/approvals, org providers/keys/budgets/analytics/audit, org-root gates + org audit on destructive mutations, platform admin aggregate dashboard (no content access). |
| AI workspace | Knowledge bases/RAG (dual-write per-model embeddings, durable ingest/migration workers, RAG wired into agents) with local OCR + embeddings and per-model Qdrant collections; async agents/versions/runs (202 queued + single durable worker, real tool/KB/memory/guardrail bindings, approvals expiry/resume); tools/MCP with SSRF guard and secrets vault; guardrails (deterministic + remote evaluators, Laya real readiness); prompts, durable evals for all 9 targets, memory vector recall/lexical fallback, traces, synchronous fail-open prompt logging, scores. |
| Auth & security | Email/password (argon2), Google OAuth (PKCE/state), verification/age gates, hardened Valkey sessions/refresh rotation, signup anti-enumeration, account deletion grace/purge, security audit log, CSRF/security headers, egress validation. |

Full feature list: [docs/reference/features.md](docs/reference/features.md). Limitations and accepted risks: [docs/security/security-limitations.md](docs/security/security-limitations.md).

## Architecture summary

```mermaid
flowchart LR
    UI["Next.js frontend :3000"] --> PW["platform-workspace :8000"]
    SDK["API clients / SDKs"] -->|"public LLM chat API"| GW["gateway :8101 (Rust)"]
    SDK -->|"public media API + agent invoke"| PW
    FE["frontend SSR :3000"] -->|"/health"| PW
    GW --> PW
    GW --> RT["provider-runtime :8102"]
    PW --> RT
    RT --> PW
    PW --> PG[("PostgreSQL 17")]
    PW --> VK[("Valkey 8")]
    PW --> QD[("Qdrant")]
    PW --> EMB["embd + TEI"]
    PW --> OCR["ocr"]
    PW -.-> LAYA["laya"]
    RT --> EXT["Provider APIs"]
```

- Two authoritative public API edges exist today (intentional cutover split): Rust `gateway` (`:8101`) for public LLM chat (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`) and `platform-workspace` (`:8000`, `api/public_gateway`) for the public media API (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) with its own API-key policy/guardrail/idempotency/accounting pipeline. Both share canonical `provider-runtime` execution and canonical PostgreSQL accounting, but policy orchestration is separate per edge; cross-edge policy-drift risk and contract-test ownership are tracked limitations/roadmap items (`docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §13.3/§14.1).
- `platform-workspace` is the sole PostgreSQL writer/owner of canonical accounting (`usage_ledger` + durable `budget_holds`), Qdrant, schedulers and one durable worker (agent/eval/KB/migration/memory passes); `provider-runtime` is the canonical provider execution boundary for all 10 endpoints + probe and resolves credentials via the platform broker without owning tables; `gateway` holds no DB engine and talks only to internal HTTP seams + operational Valkey; all frontend app calls use `apiBase()` to platform `:8000`. The Python legacy edge (`gateway-python-legacy :8103`) is removed; there is no Python public LLM chat gateway.
- Data plane: PostgreSQL 17 (system of record, 101 tables, head `p4a_async_runtime`), Valkey 8 (sessions/cache/operational rate limits/idempotency/locks/credential refs — no money authority), Qdrant 1.12.4 (per-model KB + memory vectors), local filesystem uploads, durable `outbox_events` table (durable audit/idempotency table; daily 180-day retention cleanup; no stream relay/consumer); internal ML sidecars on the `ml` network.
- Stack: Rust (Axum/Tokio) edge, Python 3.12 (FastAPI/SQLAlchemy/Alembic) platform/runtime/sidecars, Next.js 16.5.1 + React 19 frontend, Docker Compose dev deployment (12 service definitions: 11 long-running + one-shot migrate).

Start here: [docs/architecture/01-system-overview.md](docs/architecture/01-system-overview.md) and [docs/DOCUMENTATION_INDEX.md](docs/DOCUMENTATION_INDEX.md).

## Prerequisites and quick start

Requirements: Linux Docker Engine + Docker Compose v2; free loopback host ports `3000`, `8000`, `8001`, `5432`, `6379`, `8101`, `8102`; `.env` prepared from `.env.example` (never commit it). Production deployment is **not authorized** (dev-grade compose: loopback ports, no TLS/reverse proxy, dev images; see [docs/operations/deployment-readiness.md](docs/operations/deployment-readiness.md)).

```bash
cp .env.example .env
# Set at minimum: SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD,
# INTERNAL_SERVICE_TOKEN (32-byte hex), SERVICE_JWT_SECRET (required by Rust gateway)
docker compose up -d --build
```

Bare `docker compose up -d` starts all 12 service definitions (11 long-running + one-shot `migrate`): `postgres`, `valkey`, `qdrant`, `migrate`, `platform-workspace`, `provider-runtime`, `gateway`, `embd`, `tei`, `ocr`, `laya`, `frontend`. There are no compose profiles; the legacy monolith `backend` and Python edge `gateway-python-legacy` are retired. The Rust edge refuses to boot without `SERVICE_JWT_SECRET`; `migrate` applies the linear Alembic chain to head `p4a_async_runtime`.

Open `http://localhost:3000`, sign up, and verify your email (SMTP unset = dev outbox log; local sandbox reroutes mail). Public API bases: `http://localhost:8101` for the Rust public LLM chat edge (`/v1/chat/*`, `/responses`, `/messages`, `/models`, `/me`), and `http://localhost:8000` for the platform-workspace public media API (`/v1/images/*`, `/v1/videos/generations`) plus platform/in-app routes and agent invoke. Detailed setup: [docs/operations/local-development.md](docs/operations/local-development.md).

## Testing

```bash
# Backend (compose or local venv)
python -m pytest -q
docker compose exec -T platform-workspace alembic check

# Rust gateway
cd rust/gateway && cargo test --locked --offline && cargo clippy --all-targets -- -D warnings && cargo fmt --check

# Frontend
cd frontend && npx tsc --noEmit && npm run lint && npx vitest run
```

See [docs/development/testing-strategy.md](docs/development/testing-strategy.md) and [docs/development/contribution-guide.md](docs/development/contribution-guide.md). The complete source-verified topology with five Mermaid diagrams lives in [docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md](docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md).

## Documentation

- **Central index:** [docs/DOCUMENTATION_INDEX.md](docs/DOCUMENTATION_INDEX.md)
- **Architecture:** [docs/architecture/README.md](docs/architecture/README.md)
- **Low-level design:** [docs/design/README.md](docs/design/README.md)
- **Operations:** [docs/operations/README.md](docs/operations/README.md)
- **Security:** [docs/security/README.md](docs/security/README.md), policy [docs/SECURITY.md](docs/SECURITY.md)
- **Development:** [docs/development/README.md](docs/development/README.md)
- **Reference:** [docs/reference/README.md](docs/reference/README.md) (features, FAQ, roadmap, env vars, ports, glossary)
- **Brand:** [docs/BRAND.md](docs/BRAND.md)
- **Legal / compliance / open source:** [docs/legal/00-README.md](docs/legal/00-README.md), [docs/compliance/operations/README.md](docs/compliance/operations/README.md), [docs/opensource/INVENTORY.md](docs/opensource/INVENTORY.md)
- **Historical/audit archive:** [docs/archive/README.md](docs/archive/README.md) (non-authoritative; includes manual QA remediation evidence)
- **Documentation governance:** [docs/DOCUMENTATION_GOVERNANCE_REPORT.md](docs/DOCUMENTATION_GOVERNANCE_REPORT.md)

Active project rules and agent assets (`AGENTS.md`, `.opencode/`, `.agents/skills/`, `frontend/AGENTS.md`) are preserved and remain the workflow source of truth.

## Contributing

Start with [docs/development/contribution-guide.md](docs/development/contribution-guide.md). Report security issues privately per [docs/SECURITY.md](docs/SECURITY.md). Brand/visual rules: [docs/BRAND.md](docs/BRAND.md).

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE); third-party attributions in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
