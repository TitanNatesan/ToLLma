# 02 — System Context

## Context diagram

```mermaid
flowchart TB
    subgraph Actors["Actors"]
        U["End user (browser)"]
        DEV["API client / SDK / agent"]
        ADM["Platform administrator"]
        OPS["Operator"]
    end

    subgraph ToLLma["ToLLma (self-hosted)"]
        FE["Next.js frontend :3000"]
        GW["Rust gateway :8101"]
        RT["provider-runtime :8102"]
        PW["platform-workspace :8000"]
        PG[("PostgreSQL 17")]
        VK[("Valkey 8")]
        QD[("Qdrant 1.12.4")]
        EMB["embd :8002 + TEI sidecar"]
        OCR["ocr :8003"]
        LAYA["laya :8001"]
        FS[("Local filesystem storage")]
    end

    subgraph External["External systems"]
        LLM["LLM / media provider APIs (OpenAI, Anthropic, Gemini, Vertex, Bedrock, CUSTOM)"]
        MDEV["Models.dev catalog API"]
        MAIL["SMTP server (optional)"]
        OAUTH["Google OAuth (optional)"]
        HF["Model artifact sources (Hugging Face / Paddle download)"]
        EVAL["JEV / OpenAI Moderation evaluators (optional)"]
        TOOLS["MCP / external HTTP tools (operator-configured)"]
    end

    U --> FE
    ADM --> FE
    OPS --> FE
    DEV -->|"public LLM chat /v1/*"| GW
    DEV -->|"public media API + agent invoke"| PW
    FE --> PW

    GW --> PW
    GW --> RT
    GW --> VK
    PW --> RT
    RT --> PW
    RT --> LLM
    RT --> VK
    PW --> PG
    PW --> VK
    PW --> QD
    PW --> FS
    PW --> EMB
    PW --> OCR
    PW -.-> LAYA
    PW --> MDEV
    PW -.-> MAIL
    PW -.-> OAUTH
    PW -.-> EVAL
    PW -.-> TOOLS
    EMB --> HF
    OCR --> HF
```

External edges that require operator configuration (and fail closed or degrade when absent): provider credentials for external LLM/media APIs, Google OAuth client credentials, SMTP (`SMTP_HOST`; absent = dev outbox log), `HF_TOKEN` for gated models, outbound network for Models.dev sync and model downloads, policy-selected JEV/OpenAI moderation evaluators, and operator-configured MCP/external HTTP tools.

**Dual public API edges (intentional):** Rust `gateway` (`:8101`) is the authoritative public LLM chat edge (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`; media routes return 422 stubs). `platform-workspace` (`:8000`) is the authoritative public media API edge (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) with its own API-key policy/guardrail/idempotency/accounting pipeline, and also serves platform-origin agent invoke/public share/legal routes and the session app APIs. Both edges share canonical `provider-runtime` execution and canonical PostgreSQL accounting; no Python public LLM chat gateway exists, and the retired `gateway-python-legacy :8103` no longer exists. Cross-edge policy drift is a documented limitation/roadmap item (`security-limitations.md`, `roadmap.md`).

## Actors and responsibilities

| Actor | Entry surface | Authentication | Capabilities |
|---|---|---|---|
| End user | Next.js UI (`:3000`), platform API (`:8000`) | Email/password or Google OAuth session (JWT access token + refresh rotation, Valkey-backed session; HTTP-only cookies or Bearer) | Chat, providers/models, API keys, org workspaces, KB, prompts, agents, tools, guardrails, analytics, settings |
| API client / SDK / agent | Public LLM chat edge `/v1/*` on Rust gateway (`:8101`); public media API edge `/v1/images/*`, `/v1/videos/generations` and agent invoke `/v1/agents/{id}/invoke` on platform-workspace (`:8000`) | API key (`Authorization: Bearer` or `x-api-key`, hashed at rest; org/subject scope and policy verified by each edge's own pipeline); in-app app APIs also accept session cookies | Chat completions, Responses, Anthropic Messages, model list/identity, media (platform public media API edge), agent invokes (platform) |
| Platform administrator | `/admin` UI + `/api/admin/*` | Session + `platform_role = PLATFORM_ADMIN` | Aggregate platform metrics only; never conversation content, prompts, attachment bytes, or credentials |
| Operator | Terminal, Docker Compose, env, database/ops tooling | Host/container access | Stack lifecycle, migrations, backups, secret management, KEK rotation, model cache prepull |

## Trust boundaries

1. **Public edges (dual split)** — `gateway` (Rust) is the authoritative public LLM chat edge: it accepts public LLM `/v1/*` API-key traffic and validates keys via platform key-context, IP rules/key policy, reserves canonical PostgreSQL accounting, checks operational Valkey rate limits, evaluates guardrails, and calls internal services with service identity headers + `INTERNAL_SERVICE_TOKEN` or a short-lived service JWT. `platform-workspace` (`:8000`) is the authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`) with its own direct-PostgreSQL API-key authentication/policy/guardrail/idempotency/accounting pipeline, and also accepts API-key public agent-invoke and session-cookie app/UI routes; Rust media routes are 422 stubs. Both public edges converge on canonical provider-runtime execution + PostgreSQL accounting; policy/guardrail/idempotency orchestration is separate per edge (drift risk tracked).
2. **Semi-trusted execution** — `provider-runtime` executes canonical provider adapters for all 10 endpoints and redeems single-use credential refs. It holds no relational data, owns no tables, and has no schedulers/workers. `/internal/v1/invoke` and `/probe` accept only exact `gateway` and `platform-workspace` identities with header/JWT/body/request-id binding.
3. **Trusted core** — `platform-workspace` is the sole direct PostgreSQL writer/owner, canonical accounting owner (`usage_ledger` + durable `budget_holds`), and Qdrant client. It owns both schedulers, the single durable worker, KB/memory embedding pipelines, and all `/internal/v1/*` seams. Internal auth uses exact service-name allowlists plus short-lived HS256 service JWTs binding `sub` to headers/body/request-id; shared-token trust remains the residual boundary (no mTLS).
4. **Data plane** — PostgreSQL, Valkey, and Qdrant attach only to the `app-data` network; Valkey is operational/cache/coordination only (no money authority); no `tollma:events` stream relay. Postgres/Valkey expose loopback dev ports; Qdrant has no host port. Every published host port is bound to `127.0.0.1`.
5. **ML sidecars** — `embd`, `tei`, `ocr`, `laya` attach only to the `ml` network (provider-runtime is not on `ml`). `embd` and `ocr` require shared Bearer tokens for data routes; TEI is reachable only from `embd`; Laya exposes only a loopback debugging port and real `/ready` 200/503 readiness.
6. **Session cookies vs CSRF** — cookie-authenticated state-changing requests must present an allowed `Origin`/`Referer` (`api/middleware.py` `add_csrf_protection`); pure Bearer calls are exempt. Per-principal 20/60s fixed-window limits protect mutating/high-risk routes and fail closed 503 on Valkey outage.
7. **External egress** — provider `base_url` values are validated against non-public destinations (private/loopback/link-local/CGNAT/metadata denied; NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 unwrapped/validated by embedded IPv4 across core egress/tools/JEV; DNS pinned for tools/MCP, provider dials validated + redirect/image URL hops revalidated; connect-time DNS pinning remains tools/MCP-only); JEV evaluator numeric/DNS SSRF validation; tool/MCP fetch re-validates redirects and pins DNS.

## Environment posture

`ENVIRONMENT` accepts `local`, `dev`, `test`, `staging`, `prod`, `production` (and `prod*` variants). `prod*` enables fail-closed boot gates for `SECRET_KEY`, `JWT_SECRET`, `INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET` and disables debug defaults; there is no deployed staging/production environment or production compose overlay in this repository. See [`../operations/configuration.md`](../operations/configuration.md) and [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).
