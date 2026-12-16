# Provider Validation Report — ToLLma Consolidation

Date: 2026-12-16
Credentials source: `backend/.venv/.env` (test credentials; never printed, copied to repo, or logged). Secret-leak scans of live evidence/log files found no env secrets, raw API keys, or Bearer tokens. No existing credentials rotated/modified. Bounded/low-cost calls only (`max_tokens` 8–16; no media/audio/video generation calls).

## 1. Configured provider inventory (names/status only)

| Provider | Environment variables present (names only) | Status |
|---|---|---|
| OpenWebUI (CUSTOM OpenAI-compatible) | `openwebui_base_url`, `openwebui_api_key` (lowercase names in env; mapped in script) | VALID — primary full-path/free validation provider |
| OpenAI | `OPENAI_API_KEY` | VALID |
| Google Gemini | `GEMINI_API_KEY` | VALID (model list; current flash-lite model selected) |
| NVIDIA (CUSTOM OpenAI-compatible `https://integrate.api.nvidia.com/v1`) | `NVIDIA_API_KEY` | VALID after NAT64 egress fix |
| Mistral (CUSTOM `https://api.mistral.ai/v1`) | `mistral` | Credentials/model list valid; inference BLOCKED_EXTERNAL (provider account billing 402) |
| AWS Bedrock | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`, `model_name` (also present but unused by adapter: `bedrock_api_key`) | VALID (uses AWS access/secret/region) |
| Groq | `GROQ_API_KEY` | BLOCKED_EXTERNAL — provider rejects credentials (401) |
| Anthropic | not present | BLOCKED_EXTERNAL — unconfigured |
| Vertex AI | not present (`VERTEX_*` absent) | BLOCKED_EXTERNAL — unconfigured |

Local specialized inference services (not LLM BYOK providers): `embd`/`tei` embeddings, `ocr` PaddleOCR, `laya` guardrail — live stack healthy; embedding test path validated via OpenWebUI external BYOK row.

## 2. Live stack / paths validated

Stack: 11 long-running services healthy + `migrate` exited 0; host `gateway :8101` (Rust), `platform-workspace :8000`, `provider-runtime :8102`, `frontend :3000`. Migrations at `p4a_async_runtime`. Dedicated validation account created via real HTTP signup/verification (`archval.20261216053350d587@example.com`); temporary providers/models/keys created via platform APIs, exercised through the canonical path (Rust gateway → internal seams → provider-runtime → real provider → accounting/persistence), then removed via APIs. Credentials never walked directly through an SDK as the validation claim.

## 3. OpenWebUI end-to-end validation (free provider)

| Check | Result |
|---|---|
| Provider validate (`CUSTOM`) | `200 valid=true` (provider latency 1402ms / wall 2154ms) |
| Provider discover | `200`, 15 models including `gpt-oss:20b`, `nomic-embed-text:latest` |
| Chat model registration | `201`, `gpt-oss:20b`, endpoint `chat_completions` |
| Embedding model registration | `201`, `nomic-embed-text:latest`, endpoint/support `embeddings`, `supports_embeddings=true` |
| Virtual key + gateway auth | key `201`; `/v1/models` 200 (2 models); `/v1/me` 200 |
| Non-stream chat through Rust gateway | `200`, finish `stop`, content non-empty, usage `73/60/133`, request id echoed; wall 11.37s |
| Streaming chat through Rust gateway | `200 text/event-stream`, 47 deltas, terminal finish chunk `finish_reason=stop` before usage (`75/55/130`) before `[DONE]`; 3.6s |
| Embeddings canonical platform path | external embedding row `201`; `POST /api/v1/embedding-models/{key}/test` `200`, dims 768, no content returned; 3.2s; provider-runtime canonical embeddings |
| Canonical accounting (non-stream) | `usage_ledger` 1 row `source=public,status=success,provider=custom,model=gpt-oss:20b,tokens 73/60/133,input cost .0001825,output cost .0006,total .0007825,usage_estimated=false`; `budget_holds` 1 `settled,actual_tokens 133,actual_cost_micros 783`; `api_request_logs` 1 success row; no duplicates |
| Canonical accounting (stream) | `usage_ledger` 1 row success streaming=true tokens 130 total .0007375; `budget_holds` 1 settled actual 130 micros 738; projection 1 success streaming=true; no duplicates |
| Idempotency replay | same `Idempotency-Key` replay `200` in 31ms same content/usage; first ledger 1/hold 1; replay ledger 0/hold 0; same key + different payload `422 VALIDATION_ERROR` |
| Budget cap | key with `max_budget_usd=0.000001` → `403 FORBIDDEN` message budget, non-retryable; ledger=0/hold=0/projection=0 (no provider spend) |
| Client cancellation (stream disconnect after first delta) | within 0.5s ledger 1 row `cancelled,usage_estimated=true,tokens 13,cost .0000475,streaming=true`; hold settled terminal_reason `cancel`, actual_tokens 13, actual_cost_micros 48; projection cancelled; no stuck hold/duplicate |
| Invalid provider credential (isolated bogus config) | `502 INVALID_CREDENTIALS`, retryable=false, sanitized `provider error 401`; bogus secret not echoed; ledger failed cost 0; hold refunded; projection failed |
| Unknown model | `404`, code `MODEL_NOT_FOUND`, retryable=false; ledger=0/hold=0/projection=0 |
| Revoked virtual key | pre `200`; platform delete `204`; immediate gateway `/v1/me` `401 UNAUTHENTICATED` in 4–6ms (post-fix); after delay also 401; invalid key 401 |
| Final reviewer-fix live smoke | nonstream `200` usage 70/42/112 (ledger/hold/projection consistent); stream `200` 114 deltas finish/usage/done order correct usage 72/122/194 (ledger/hold/projection consistent); unknown model 404 `MODEL_NOT_FOUND`; immediate revoke 401 in 4.0ms; no regressions |

## 4. Other configured providers (bounded live validation)

All calls were through the canonical `Rust gateway → provider-runtime → provider → canonical accounting` path unless noted; unary calls used `max_tokens=8` (OpenWebUI 16); streaming calls used `max_tokens=8`, one each.

| Provider | Model | Validate / discover | Non-stream chat | Streaming chat | Accounting verified | Status |
|---|---|---|---|---|---|---|
| OpenAI | `gpt-4o-mini` | `200 valid`, 94 models | `200` 2.52s finish stop usage 10/8/18 | `200` SSE, 8 deltas, finish `length` → usage 14/8/22 → `[DONE]`, 5.69s | ledger success cost .0000063 / .0000069; hold settled micros 7; projection 1 each | **VALID — non-stream + streaming pass** |
| Gemini | `gemini-3.5-flash-lite` (from discovered list) | `200 valid`, 50 models | `200` 1.36s finish stop usage 4/1/5 | `200` SSE, 2 deltas, finish `stop` → usage 8/4/12 → `[DONE]`, 5.49s | ledger success cost .0000037 / .0000124; hold settled micros 4/13; projection 1 each | **VALID — non-stream + streaming pass** (initial attempt with deprecated `gemini-2.5-flash-lite` returned provider 404; switched to current listed model) |
| NVIDIA CUSTOM | `minimaxai/minimax-m3.1-flash` | `200 valid`, 33 models (after NAT64 fix) | `200` 1.28s finish stop usage 181/8/189 (cached 128) | `200` SSE, 5 deltas, finish `length` → usage 185/8/193 (cached 128, reasoning 7) → `[DONE]`, 6.01s | ledger success .000017604 / .000018324; hold settled micros 18/19; projection 1 each | **VALID — non-stream + streaming pass** |
| AWS Bedrock | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | `200 valid`, 235 models | `200` 1.99s finish stop usage 10/4/14 | `200` SSE, 2 deltas, finish `max_tokens` → usage 15/8/23 → `[DONE]`, 5.91s | ledger success .0000201396 / .0000364062; hold settled micros 21/37; projection 1 each | **VALID — non-stream + streaming pass** (uses AWS access/secret/region) |
| Mistral CUSTOM | discovered 51; `ministral-3b-latest` attempted | `200 valid`, 51 models | `502 PROVIDER_ERROR`, retryable=false, sanitized `provider payment required` (fixed after initial raw 402); failed ledger cost 0, hold refunded, projection failed | not executed (provider account blocked) | failed accounting verified | **BLOCKED_EXTERNAL — provider billing/subscription 402** |
| Groq | — | validate `200 valid=false provider rejected credentials (401)`, 0 models | not called | not called | n/a | **BLOCKED_EXTERNAL — invalid provider credentials** |
| Anthropic | — | env not configured | not called | not called | n/a | **BLOCKED_EXTERNAL — unconfigured** |
| Vertex AI | — | env not configured | not called | not called | n/a | **BLOCKED_EXTERNAL — unconfigured** |

## 5. Defects found during live validation and remediation status

| Defect | Evidence | Fix | Revalidation |
|---|---|---|---|
| Rust SSE omitted terminal `finish_reason` for text-only streams | 47 deltas + usage + `[DONE]` but zero finish frames | `rust/gateway/src/sse.rs` always emits finish chunk (normalized `tool_use→tool_calls`, text fallback `stop`) before usage/`[DONE]`; vectors updated | OpenWebUI + OpenAI/Gemini/NVIDIA/Bedrock streams all finish-before-usage-before-done; Rust 284 tests |
| Revoked virtual key valid up to 30s through cached Rust key context | immediate `/v1/me` 200 after delete; only after 31.5s 401 | Rust cached-hit path checks Valkey tombstone + platform invalidation/version and fails closed on store error | Immediate revocation 401 in 4–6ms live; tests added |
| NAT64 egress rejection blocked public NVIDIA host | egress rejected `64:ff9b::4b02:7177` etc. as reserved | shared `is_public_ip` unwraps well-known NAT64/IPv4-mapped IPv6 and validates embedded IPv4; tools/JEV aligned | NVIDIA provider create/validate/discover/chat 200 live |
| Unknown model returned `NOT_FOUND` instead of `MODEL_NOT_FOUND` | 404 with code NOT_FOUND | Rust maps catalog not-found to 404 `MODEL_NOT_FOUND` (other 404 remain NOT_FOUND) | Live 404 MODEL_NOT_FOUND; ledger/hold 0 |
| Provider 402 mapped retryable `PROVIDER_ERROR` with raw body | Mistral 402 returned retryable=true + provider subscription text | normalize 402 non-retryable `PROVIDER_ERROR`, fixed message `"provider payment required"`, provider_status/code preserved, no raw body | Live Mistral 502 retryable=false message sanitized; ledger failed cost 0/hold refunded |
| Gemini deprecated model choice (validation setup) | provider 404 for `gemini-2.5-flash-lite` | selected currently listed `gemini-3.5-flash-lite` | Live unary + streaming 200 |

Note: OpenAI/Bedrock/NVIDIA/Gemini paid validation calls were bounded and single-attempt; media/audio/video generation endpoints were not invoked (cost/capability boundary) — provider-runtime media endpoints are covered by hermetic tests and stack probes. External live MCP verification remains `BLOCKED_EXTERNAL` (no public MCP server/credentials; SSRF policy blocks loopback/private targets by design).

## 6. Cleanup and remaining records

- All temporary validation providers/models/keys/secrets deleted via normal platform APIs (`204`), except the validation account's auto-created `Primary key` remains active/verified; soft-deleted rows remain per soft-delete semantics.
- Immutable audit/accounting rows remain for validation requests (~22 each `usage_ledger`/`budget_holds`/`api_request_logs` at final counted point); no direct DB writes/deletes; no volumes modified/deleted; no credentials exposed (secret-leak scans clean).
- Evidence files in `/tmp/opencode/archval*` are temporary outside the repo; no secrets included.
