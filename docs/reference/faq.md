# ToLLma FAQ

> The Open Source AI Gateway for Models and Agents.

## Is ToLLma a ChatGPT clone?

No. Chat is one surface alongside a provider/model management plane, a metered public gateway, organizations/teams/permissions, API keys with budgets, analytics/admin, knowledge bases, agents/tools, guardrails, and observability. It is not a chat UI wrapper.

## Is ToLLma an OpenAI wrapper?

No. OpenAI is one of six provider families (`OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`). Requests translate into a provider-agnostic internal shape and dispatch to endpoint-aware adapters, including Anthropic-native, Gemini, Vertex, Bedrock Converse, and any OpenAI-compatible endpoint. OpenAI/Anthropic/Responses-compatible API surfaces are exposed for external clients.

## How is ToLLma structured?

Two authoritative public API edges exist today: a Rust edge gateway (`gateway :8101`) serving public LLM chat `/v1/*` (chat/responses/messages/models/me; media routes 422 stubs), and `platform-workspace :8000`, which is the authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`) with its own API-key policy/guardrail/idempotency/accounting pipeline plus platform/workspace APIs, persistence, in-app streaming/attachments, internal seams, schedulers, and one durable worker. A canonical provider runtime (`provider-runtime :8102`) executes all 10 provider endpoints + probe; both public edges share canonical runtime execution and canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`), not a shared cross-edge policy engine (drift risk tracked). There is no Python public LLM chat gateway; the retired Python legacy edge (`gateway-python-legacy :8103`) is removed. Sidecars: `embd` + `tei` (embeddings), `ocr` (PaddleOCR), `laya` (guardrail judge). Data: PostgreSQL 17 (101 tables, head `p4a_async_runtime`), Valkey 8 (operational only), Qdrant 1.12.4. Full architecture: [`../architecture/01-system-overview.md`](../architecture/01-system-overview.md).

## Can I self-host ToLLma?

Yes — primary deployment model. `cp .env.example .env`, set secrets (`SECRET_KEY`, `JWT_SECRET`, `POSTGRES_PASSWORD`, `INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET`), then `docker compose up -d --build` starts the dev stack with loopback-bound ports. It requires Docker Engine on Linux. This is dev-grade; production deployment is not authorized and requires the items in [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).

## Is it production ready?

No production deployment exists in the repo (no TLS/reverse proxy, dev images, no external secret store, no automated backups/observability collector). Local verification and manual QA remediation are green, and the Rust edge runs live locally, but production cutover is NOT AUTHORIZED. See [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).

## Why does the Rust edge return 422 for images/video and 404 for agent invoke?

Images/video are intentionally out of Rust scope: Rust returns 422 `not_implemented` stubs, while the authoritative public media API edge is `platform-workspace` (`:8000`, `api/public_gateway`, e.g. `http://localhost:8000/v1/images/generations`) with its own API-key policy/guardrail/idempotency/accounting pipeline sharing canonical provider-runtime and PostgreSQL accounting. `POST /v1/agents/{id}/invoke` is platform-origin-only (`platform-workspace :8000`) because agent queueing/approvals/execution stay on the platform plane; no duplicate Rust route exists or is planned (DEF-QA-09). The split means two separately implemented public-edge policy pipelines (Rust LLM chat vs platform media); cross-edge drift risk and parity contract-test ownership are tracked.

## Where do model prices/capabilities come from?

Models.dev is the sole external catalog source (`provider_catalog`, `canonical_model`, `model_repository`), synced at startup and every 6h with last-known-good preservation. Missing upstream fields are never fabricated; per-model overrides can be stored on registered models. LiteLLM/OpenRouter are not catalog sources (legacy adapter notes only). See [`../design/providers-and-models/models-dev-source-schema.md`](../design/providers-and-models/models-dev-source-schema.md).

## How do budgets behave when Valkey is down?

Canonical accounting is PostgreSQL-authoritative (`usage_ledger` + durable `budget_holds`): reserve/finalize/refund/snapshot fail closed 503 on DB/accounting outage, so money caps and pools remain enforced. Valkey holds operational rate-limit windows, idempotency claims, credential refs and caches — operational rate windows and idempotency fail open on Valkey outage (accepted availability trade-off), while per-principal high-risk/mutation limits and sessions fail closed. See [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md).

## What happens to my data on account deletion?

Delete request starts a 15-day grace period (restorable, reminders at 7d/1d); purge deletes owned rows, Qdrant points, storage blobs, sessions, and records a `PurgeAuditLog` row. Any active legal hold defers purges globally (fail-closed). If you are sole root of an active org, transfer root first. Prompt-log bodies expire per retention settings while metadata rows remain. See privacy/retention docs under `docs/compliance/privacy/`.

## Is prompt logging on by default?

No. Prompt logging is opt-in (default disabled; input/output capture additionally default off). When enabled, bodies are encrypted at rest, retention expires bodies, zero-retention privacy policy suppresses capture, and exports are metadata-only. Settings → Logging configures per workspace/key precedence.

## Can I use ToLLma commercially?

Yes. Apache License 2.0 permits commercial use, modification, and distribution; see `LICENSE` and `NOTICE`. Brand usage guidance is in [`../BRAND.md`](../BRAND.md).

## What is planned but not implemented?

Billing/subscriptions/invoicing, per-message share links, background export job queue, MaxMind GeoIP enrichment (hook exists), multi-replica scheduler leader election, GPU inference configuration, schema-per-service split (plan-only), dual public-edge policy consolidation/cross-edge parity contract-test ownership, outbox consumer beyond the implemented 180-day retention hard-purge, production deployment hardening (incl. mTLS), MFA, pre-auth `/v1` limiter, OTel collector/alerting, automated backups, full Rust edge media/agent routes, and external MCP live verification (requires public HTTPS server + creds). See [roadmap.md](roadmap.md) and [`../security/security-limitations.md`](../security/security-limitations.md).
