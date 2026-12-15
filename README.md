# ToLLma

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **Toll to your Large Language Models & Agents**

**The Open Source AI Gateway for Models and Agents.** ToLLma is a self-hosted gateway, provider/model management plane, chat workspace, and governance/observability platform. Register providers once, manage models with Models.dev-backed metadata, serve OpenAI/Anthropic-compatible APIs with hard budgets and analytics, and operate multi-tenant workspaces with knowledge bases, agents, tools, and guardrails.

## Capabilities

| Area | What is implemented |
|---|---|
| Public gateway | Rust edge `gateway` (`:8101`) serving OpenAI Chat Completions (JSON + SSE), Responses, Anthropic Messages, `/v1/models`, `/v1/me`; Python fallback `gateway-python-legacy` (`:8103`) retains full `/v1/*` media and in-app streaming/cancel/reattach. Images/video return 422 on the Rust edge by design; agent public invoke is platform-origin only. |
| Providers & models | Six provider families (`OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`), validation/discovery wizard, encrypted credentials (KEK envelopes), endpoint-aware routing, Models.dev-only model repository sync, embedding model registry. |
| Chat workspace | Streaming chat, branching message tree (regenerate/edit/select), compaction, attachments, reasoning display, full-text search, complete-tree public shares, MD/JSON/PDF exports. |
| API keys & budgets | `tma_sk_live_*` keys (hash-only at rest, shown once) with hard budgets, rate limits, IP allow/deny, per-model permissions, routing strategies/decisions, budget pools/holds, analytics. |
| Governance | Organizations, flat teams, allow-only permission sets, invitations/approvals, org providers/keys/budgets/analytics/audit, platform admin aggregate dashboard (no content access). |
| AI workspace | Knowledge bases/RAG with local OCR + embeddings and per-model Qdrant collections; agents/versions/runs/approvals; tools/MCP with SSRF guard and secrets vault; guardrails (deterministic + remote evaluators); prompts, evals, memory, traces, prompt logging, scores. |
| Auth & security | Email/password (argon2), Google OAuth (PKCE/state), verification/age gates, hardened Valkey sessions/refresh rotation, signup anti-enumeration, account deletion grace/purge, security audit log, CSRF/security headers, egress validation. |

Full feature list: [docs/reference/features.md](docs/reference/features.md). Limitations and accepted risks: [docs/security/security-limitations.md](docs/security/security-limitations.md).

## Architecture summary

```mermaid
flowchart LR
    UI["Next.js frontend :3000"] --> PW["platform-workspace :8000"]
    UI --> GW["gateway :8101 (Rust)"]
    UI --> GWP["gateway-python-legacy :8103"]
    SDK["API clients / SDKs"] --> GW
    SDK --> GWP
    GW --> PW
    GW --> RT["provider-runtime :8102"]
    GWP --> PW
    GWP --> RT
    PW --> PG[("PostgreSQL 17")]
    PW --> VK[("Valkey 8")]
    PW --> QD[("Qdrant")]
    PW --> EMB["embd + TEI"]
    PW --> OCR["ocr"]
    PW --> LAYA["laya"]
    RT --> EXT["Provider APIs"]
```

- `platform-workspace` is the sole PostgreSQL writer and owner of schedulers/outbox/KB workers; `provider-runtime` executes provider calls and resolves credentials via the platform broker without owning tables; `gateway` holds no DB engine and talks only to internal HTTP seams + Valkey; `gateway-python-legacy` is the retained fallback/full edge.
- Data plane: PostgreSQL 17 (system of record), Valkey 8 (sessions/cache/limits/locks), Qdrant 1.12.4 (per-model vectors), local filesystem uploads; internal ML sidecars on the `ml` network.
- Stack: Rust (Axum/Tokio) edge, Python 3.12 (FastAPI/SQLAlchemy/Alembic) platform/runtime/sidecars, Next.js 16.5.1 + React 19 frontend, Docker Compose dev deployment.

Start here: [docs/architecture/01-system-overview.md](docs/architecture/01-system-overview.md) and [docs/DOCUMENTATION_INDEX.md](docs/DOCUMENTATION_INDEX.md).

## Prerequisites and quick start

Requirements: Linux Docker Engine + Docker Compose v2; free loopback host ports `3000`, `8000`, `8001`, `5432`, `6379`, `8101`, `8102`, `8103`; `.env` prepared from `.env.example` (never commit it). Production deployment is **not authorized** (dev-grade compose: loopback ports, no TLS/reverse proxy, dev images; see [docs/operations/deployment-readiness.md](docs/operations/deployment-readiness.md)).

```bash
cp .env.example .env
# Set at minimum: SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD,
# INTERNAL_SERVICE_TOKEN (32-byte hex), SERVICE_JWT_SECRET (required by Rust gateway)
docker compose up -d --build
```

Bare `docker compose up -d` starts all 13 services: `postgres`, `valkey`, `qdrant`, `migrate`, `platform-workspace`, `provider-runtime`, `gateway-python-legacy`, `gateway`, `embd`, `tei`, `ocr`, `laya`, `frontend`. There are no compose profiles; the legacy monolith `backend` is retired. The Rust edge refuses to boot without `SERVICE_JWT_SECRET`.

Open `http://localhost:3000`, sign up, and verify your email (SMTP unset = dev outbox log; local sandbox reroutes mail). Public API base: `http://localhost:8000` for platform/in-app routes, `http://localhost:8101` for Rust edge `/v1/*` routes (fallback `http://localhost:8103`). Detailed setup: [docs/operations/local-development.md](docs/operations/local-development.md).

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

See [docs/development/testing-strategy.md](docs/development/testing-strategy.md) and [docs/development/contribution-guide.md](docs/development/contribution-guide.md).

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
