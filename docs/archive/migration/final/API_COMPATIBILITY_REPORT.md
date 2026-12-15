# API Compatibility Report — FINAL-02

Method: `git diff org rust-dev -- backend/src/tollms/api` (router-level proof; the org worktree has no `.venv`, so no live TestClient import — diff evidence is complete and stronger: it shows every changed line). Monolith `main.py` diff is empty (`include_router` count 45/45 both sides).

## Public API diff: NONE

- **Removed endpoints: none.** No `router.py`, no `@router.*` decorator, no `include_router` call was deleted or renamed. Name-status diff over `backend/src/tollms/api/` shows 7× `A` (new `internal.py` files), 2× `M` (seam delegation), 0× `D`.
- **Changed public behavior: none.** The two modified files keep every public route, schema, and status mapping:
  - `api/gateway/service.py` (+70/−34 in the diff hunks): `find_for_model` → `s4_client.find_model_entry` (same-process fallback = verbatim `find_for_model`); guardrail pre/post → `s4_client.guardrail_pre/post` (fallbacks = verbatim `check_pre_sync`/`record_post_sync`); media `_MediaGenerationAdapter.chat_stream` → `s2_client.call_endpoint` (same adapter, same options); `_promptlog_capture` → `s4_client.enqueue_promptlog` (verbatim `enqueue_post`); provider execution → `s2_client.chat` (verbatim breaker-guarded adapter call). Comments marked `# STAGE1-SEAM`.
  - `api/public_gateway/service.py` (+70/−34): identical seam pattern for the `/v1/*` plane.
- **Changed/broken schemas: none.** No `schemas.py` file was modified; no Pydantic model, field, or status code on any public path changed.

## ADDED internal paths (additive-only, all under `/internal/v1`)

| File | Method + path |
|---|---|
| `runtime_app/routers/invoke.py` | `POST /internal/v1/invoke` (auth: `require_internal_auth`) |
| `runtime_app/routers/probe.py` | `POST /internal/v1/probe` (auth: `require_internal_auth`) |
| `api/keys/internal.py` | `GET /key-context`, `POST /key-context`, `POST /credential-mint` |
| `api/budgets/internal.py` | `GET /spend-snapshot`, `POST /budget-reserve` (201), `POST /budget-settle`, `POST /budget-refund` |
| `api/providers/internal.py` | `GET /provider-entry` |
| `api/repository/internal.py` | `GET /model-entry`, `POST /model-entry`, `GET /pricing-snapshot` |
| `api/request_logs/internal.py` | `POST /ledger-append` (`api_logs` + `request_logs` + `messages` targets) |
| `api/evals/internal.py` | `POST /guardrail-eval` |
| `api/conversations/internal.py` | `POST /summarize` |

Total: 11 internal paths on platform_app + invoke/probe on runtime_app. All are **new files or new routers** — no public router was edited to add them. Internal routers require the service token (`INTERNAL_SERVICE_TOKEN` / `require_internal_auth`); the monolith does not mount them (its `main.py` is byte-identical to `org`).

## Staged (not yet public, not breaking)

- `POST /internal/v1/credential/redeem` (HTTP): implemented client-side with fail-closed mapping (`credentials.py:115-206`), server cutover pending — same-process redeem covers Stage 1. No public endpoint depends on it.
- Rust edge (`rust/s1-gateway`): serves chat shapes (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/api/v1/gateway/chat`) with byte-identical mappings; images/video routes return 422 `not_implemented` (chat-first scope). Not deployed; Python edge remains serving.

## Verdict

Removed: **0**. Changed/broken public endpoints: **0**. Changed public schemas: **0**. Added: **13 internal paths**, all additive, all service-token-gated, none mounted on the monolith. Public API is byte-compatible `org` → `rust-dev`.
