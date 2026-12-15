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
        GWP["gateway-python-legacy :8103"]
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
    end

    U --> FE
    ADM --> FE
    OPS --> FE
    DEV --> GW
    DEV --> GWP
    FE --> PW
    FE --> GW
    FE --> GWP

    GW --> PW
    GW --> RT
    GW --> VK
    RT --> PW
    RT --> LLM
    RT --> VK
    GWP --> PW
    GWP --> RT
    GWP --> PG
    GWP --> VK
    PW --> PG
    PW --> VK
    PW --> QD
    PW --> FS
    PW --> EMB
    PW --> OCR
    PW --> LAYA
    GWP --> EMB
    GWP --> OCR
    GWP --> LAYA
    PW --> MDEV
    PW --> MAIL
    PW --> OAUTH
    EMB --> HF
    OCR --> HF
```

External edges that require operator configuration (and fail closed or degrade when absent): provider credentials for external LLM APIs, Google OAuth client credentials, SMTP (`SMTP_HOST`; absent = dev outbox log), `HF_TOKEN` for gated models, outbound network for Models.dev sync and model downloads.

## Actors and responsibilities

| Actor | Entry surface | Authentication | Capabilities |
|---|---|---|---|
| End user | Next.js UI (`:3000`), platform API (`:8000`) | Email/password or Google OAuth session (JWT access token + refresh rotation, Valkey-backed session; HTTP-only cookies or Bearer) | Chat, providers/models, API keys, org workspaces, KB, prompts, agents, tools, guardrails, analytics, settings |
| API client / SDK / agent | Public edge `/v1/*` on Rust gateway (`:8101`); `/v1/agents/{id}/invoke` on platform origin (`:8000`) | API key (`Authorization: Bearer` or `x-api-key`, hashed at rest; org/subject scope and policy verified) | Chat completions, Responses, Anthropic Messages, model list/identity, media on Python edge, agent invokes |
| Platform administrator | `/admin` UI + `/api/admin/*` | Session + `platform_role = PLATFORM_ADMIN` | Aggregate platform metrics only; never conversation content, prompts, attachment bytes, or credentials |
| Operator | Terminal, Docker Compose, env, database/ops tooling | Host/container access | Stack lifecycle, migrations, backups, secret management, KEK rotation, model cache prepull |

## Trust boundaries

1. **Untrusted edge** — `gateway` (Rust) and `gateway-python-legacy` accept external clients. Both validate API keys, enforce IP rules/key policy, reserve budgets, and call internal services with service identity headers + `INTERNAL_SERVICE_TOKEN` (or short-lived service JWT for the Rust edge).
2. **Semi-trusted execution** — `provider-runtime` executes provider adapters and redeems single-use credential refs. It holds no relational data, owns no tables, and has no schedulers/workers.
3. **Trusted core** — `platform-workspace` is the sole database writer and owns schedulers, outbox relay, KB ingest/purge workers, outbox relay and prompt-log queue. All internal routes require `require_internal_auth` plus canonical service identity and `X-Request-ID`.
4. **Data plane** — PostgreSQL, Valkey, and Qdrant attach only to the `app-data` network and have no host exposure except loopback dev ports for Postgres/Valkey; Qdrant has no host port. Every published host port is bound to `127.0.0.1`.
5. **ML sidecars** — `embd`, `tei`, `ocr`, `laya` attach only to the `ml` network. `embd` and `ocr` require shared Bearer tokens for data routes; TEI is reachable only from `embd`; Laya exposes only a loopback debugging port.
6. **Session cookies vs CSRF** — cookie-authenticated state-changing requests must present an allowed `Origin`/`Referer` (`api/middleware.py` `add_csrf_protection`); pure Bearer calls are exempt.
7. **External egress** — provider `base_url` values and agent tool/MCP endpoints are validated against non-public destinations (private/loopback/link-local/metadata denied; DNS pinned for provider egress; tool fetch re-validates redirects).

## Environment posture

`ENVIRONMENT` accepts `local`, `dev`, `test`, `staging`, `prod`, `production` (and `prod*` variants). `prod*` enables fail-closed boot gates for `SECRET_KEY`, `JWT_SECRET`, `INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET` and disables debug defaults; there is no deployed staging/production environment or production compose overlay in this repository. See [`../operations/configuration.md`](../operations/configuration.md) and [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).
