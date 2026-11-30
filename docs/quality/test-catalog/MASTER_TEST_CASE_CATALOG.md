# MASTER TEST CASE CATALOG (Part 7)

- Branch: `rust-dev`. Source: `docs/quality/specifications/DETAILED_FUNCTIONAL_REQUIREMENTS.md` + `REQUIREMENT_TRACEABILITY_MATRIX.md` (220 requirements, all `SPECIFIED`) + `docs/quality/discovery/*` + `docs/quality/baseline/DEEP_TESTING_BASELINE.md`.
- TC ID scheme: `TC-<REQ>-<nn>`. Category: HAPPY / NEG / BOUND / SEC / INT / STATE / UI.
- Mark: `EXISTING <path>:<line>` (verified test def, runnable as `pytest <path> -k <name>` / `vitest <path>` / `cargo test`) or `NEW` (write in Part 8; TEST-GAP priority).
- Evidence slot `Actual` is filled in Part 8. All backend paths relative to `backend/tests/` unless noted; frontend relative to `frontend/src/`; rust relative to `rust/gateway/`.
- Conventions: `U`=fresh verified user, `A`=platform admin, `K`=active API key, `CK`=chat key. Valkey/Postgres live at `127.0.0.1:6379` / `5432` (baseline).

## A. Requirement → test cases

### SEC-AUTH (12)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-AUTH-001-01 | SEC-AUTH-001 | HAPPY | none | valid email + strong pw | 1) POST /auth/signup; 2) assert 201 + users row unverified; 3) assert Valkey `verify_email:{hash}` + SMTP queued | 201 AuthResponse; no session until verify | EXISTING test_auth.py:29 |
| TC-AUTH-001-02 | SEC-AUTH-001 | NEG | none | weak pw; dup email | 1) weak pw → 422; 2) repeat email → 409 | policy/duplicate rejected, no row/token on 422 | EXISTING test_auth.py:29 |
| TC-AUTH-002-01 | SEC-AUTH-002 | HAPPY | unverified U + token | token | 1) GET /auth/verify?token=T; 2) replay same T | valid → verified + session; replay → success, no double side-effects | EXISTING test_auth.py:62 |
| TC-AUTH-002-02 | SEC-AUTH-002 | NEG | — | tampered/expired token | 1) tamper → 401; 2) expired → 410; 3) resend → new token, old dead | 401/410; resend re-issues | EXISTING test_auth.py:83; test_email_verification.py:201 |
| TC-AUTH-003-01 | SEC-AUTH-003 | HAPPY | unverified-minor U | dob + confirm=true | 1) gated route → 403 AgeConfirmationRequired; 2) POST confirm-age true; 3) retry gated route | 403 then pass; `age_confirmed` SET | EXISTING test_legal_age.py:18 |
| TC-AUTH-003-02 | SEC-AUTH-003 | NEG | minor U | confirm=false/refused | 1) POST confirm-age false | 403 persists; interplay with FUN-PRIV-005 acceptance recorded | EXISTING test_legal_age.py:32 |
| TC-AUTH-004-01 | SEC-AUTH-004 | HAPPY | verified active U | correct email+pw | 1) POST /auth/login; 2) assert access+refresh cookies + session row | 200 AuthResponse; `login_attempts` reset | EXISTING test_auth.py:110 |
| TC-AUTH-004-02 | SEC-AUTH-004 | SEC | U exists | N wrong pw (threshold per `core/config.py` `login_max_attempts`) | 1) fail N× → 401s; 2) N+1th (even correct pw) → 423 + Retry-After; 3) after `login_lockout_seconds` → login works | lockout enforced; OAuth-only user → 401 hint | EXISTING test_phase2_security.py:121; test_phase2_security.py:140 |
| TC-AUTH-005-01 | SEC-AUTH-005 | HAPPY | valid `oauth_state` in Valkey | code+state | 1) GET /auth/google/callback; 2) new email → provision; 3) existing email → link | 200 AuthResponse both paths | EXISTING test_auth.py + test_email_verification.py:297 |
| TC-AUTH-005-02 | SEC-AUTH-005 | NEG | — | state mismatch; provider 500 | 1) mismatch → 401; 2) provider error → 502 | no user row on failure | EXISTING test_auth.py (matrix B5) |
| TC-AUTH-006-01 | SEC-AUTH-006 | HAPPY | session holder | refresh cookie | 1) POST /auth/refresh → new pair; 2) reuse old → 401; 3) POST /auth/logout → session gone | single-use rotation; family revoked on reuse | EXISTING test_auth.py:192; test_session_hardening.py:90; test_session_hardening.py:119 |
| TC-AUTH-006-02 | SEC-AUTH-006 | SEC | 2 concurrent refreshes | same refresh token | 1) fire 2× concurrently | exactly one winner 200, loser 401 by design | EXISTING test_session_hardening.py:119 |
| TC-AUTH-006-03 | SEC-AUTH-006 | SEC | admin A | any uid | 1) POST /security/revoke-all as non-admin → 403; 2) as admin → 200, sessions cleared | 403/200 per role | EXISTING test_security_audit.py:132 |
| TC-AUTH-007-01 | SEC-AUTH-007 | HAPPY | local account | email then token+strong pw | 1) POST forgot (existing) → 200; 2) POST forgot (unknown) → 200 same shape/timing; 3) reset with token → 200; 4) reuse token → 401 | enumeration-safe; single-use hashed token | EXISTING test_password_reset.py:172; test_password_reset.py:218 |
| TC-AUTH-007-02 | SEC-AUTH-007 | NEG | — | weak new pw | 1) reset with weak pw → 422 | no change; token not consumed | EXISTING test_password_reset.py:218 |
| TC-AUTH-008-01 | SEC-AUTH-008 | HAPPY | deleted U within retention | restore flag | 1) delete-request → 202; 2) login → 403 AccountPendingDeletion; 3) restore → `deleted_at` NULL + login works | restore pre-purge; purge writes `purge_audit` | EXISTING test_account_deletion.py:187; test_account_deletion.py:322 |
| TC-AUTH-008-02 | SEC-AUTH-008 | HAPPY | retention elapsed | — | 1) run purge sweep; 2) login → 404; 3) assert `purge_audit` row | post-purge 404; failure rolls back | EXISTING test_account_deletion.py:484; test_account_deletion.py:558 |
| TC-AUTH-009-01 | SEC-AUTH-009 | SEC | unverified U; stale-auth U | guarded routes | 1) unverified → settings/sensitive → 403 EmailVerificationRequired; 2) stale auth → sensitive op 403 | tiers enforced via `dependencies.py:48,80,96,118` | EXISTING test_email_verification.py:76; test_email_verification.py:146 |
| TC-AUTH-010-01 | SEC-AUTH-010 | SEC | regular U; admin A | GET /api/admin/* + SSE stream | 1) as U → 403 all 13 + stream; 2) as A → 200 | non-admin 403, incl. stream terminal | EXISTING admin/test_admin_access.py:206; admin/test_admin_access.py:217 |
| TC-AUTH-011-01 | SEC-AUTH-011 | SEC | — | burst over scope limit | 1) burst login/resend/verify → 429 + Retry-After; 2) bucket math pinned | fixed-window per scope+IP | EXISTING test_audit_ratelimit.py:168; test_phase2_security.py:98 |
| TC-AUTH-011-02 | SEC-AUTH-011 | INT | Valkey down | auth request | 1) stop Valkey; 2) auth path → fail-closed 503 (gateway) per matrix | deny, never bypass | EXISTING test_audit_ratelimit.py:268 |
| TC-AUTH-012-01 | SEC-AUTH-012 | HAPPY | secrets set | login | 1) access 15m / refresh 30d accepted; 2) expired access + valid refresh → 401 then refresh-once + retry succeeds | dual transport httpOnly cookie + Bearer | EXISTING test_auth.py:110; store/auth.test.ts:37 |

### API-PUB (8)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-PUB-001-01 | API-PUB-001 | HAPPY | K + model | OpenAI chat body + Idempotency-Key ≤128 | 1) POST /v1/chat/completions (JSON + SSE); 2) assert `text/event-stream` + `X-Accel-Buffering:no`; 3) replay → identical body | 200; full deny matrix mapped | EXISTING public_gateway/test_unified_policy.py:199; test_sdk_compat.py:65; test_sdk_compat.py:198 |
| TC-PUB-002-01 | API-PUB-002 | HAPPY | K + reasoning-capable model | Responses body | 1) POST /v1/responses; 2) assert reasoning tokens priced separately | reasoning preserved end-to-end | EXISTING test_openai_responses_tools.py:115; test_cross_reasoning_provider.py:474 |
| TC-PUB-003-01 | API-PUB-003 | HAPPY | K + capable model | Anthropic messages + tools | 1) POST /v1/messages; 2) tool-use streaming shape parity | Anthropic-shaped SSE/response | EXISTING test_anthropic_tool_use.py:185; test_anthropic_tool_streaming.py:142 |
| TC-PUB-004-01 | API-PUB-004 | HAPPY | valid K | — | 1) GET /v1/me → key context; 2) GET /v1/models → allow-list only; 3) assert `last_used` touched | 200; models filtered by key | EXISTING test_sdk_compat.py:112; test_sdk_compat.py:126 |
| TC-PUB-005-01 | API-PUB-005 | HAPPY | K + image model | size/prompt; multipart edits | 1) POST /v1/images/generations; 2) POST /v1/images/edits (image+mask); 3) bad file → 413/422 | media ledger row; `actual_image_cost` pre-auth | EXISTING test_media.py:16; test_media.py:80 |
| TC-PUB-006-01 | API-PUB-006 | HAPPY | K + video model | prompt+size/duration | 1) POST /v1/videos/generations → job handle; 2) poll generations API to terminal | 202-style handle; ledger on completion; 256 KiB idem cap on media | EXISTING test_media.py:16 |
| TC-PUB-007-01 | API-PUB-007 | HAPPY | running generation | offset/cursor | 1) stream; 2) disconnect; 3) GET .../stream/{id}?cursor=… | reconnect loses no committed chunks; CancelledError unwrapped, no error event | EXISTING test_generations.py:207; test_streaming_regeneration_tree.py:108 |
| TC-PUB-008-01 | API-PUB-008 | HAPPY | K | same key+body twice; fingerprint variant | 1) POST twice same fingerprint → second replays, single charge; 2) concurrent same fp → one 409 `conflict_in_progress` + Retry-After 5; 3) changed model/params → new execution; 4) client polls `wait_for_result` ≤30s | exactly-once per fp (IN_PROGRESS 600s per `idempotency.py:52`; COMPLETED 24h `:53`) | EXISTING test_reliability_p2b.py:239; test_reliability_p2b.py:274; test_idempotency_scoped_p1.py:87 |

### FUN-GTW (12)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-GTW-001-01 | FUN-GTW-001 | SEC | active K; rotated K | Bearer `tollms_*` / x-api-key; bad/missing | 1) valid → context; 2) rotated → 401 within TTL window; 3) tombstoned + warm cache → 401; 4) missing/bad → uniform 401 | tombstone-wins; `last_used` touched; no oracle | EXISTING test_audit_keys_ip.py:313; test_audit_keys_ip.py:333 |
| TC-GTW-002-01 | FUN-GTW-002 | SEC | key with CIDR rules | in-range / out-range IP; spoofed XFF | 1) match → allow; 2) else 403; 3) XFF spoof from untrusted range → denied; IPv4-mapped normalized | `policy_client_ip:133` enforced | EXISTING keys/test_api_keys.py:115 |
| TC-GTW-003-01 | FUN-GTW-003 | NEG | K + registry | unknown label; text-only model + image endpoint | 1) unknown → 404 ModelNotFound; 2) image on text-only → 422 ModelNotCapable | triple (provider,model,endpoint) gated | EXISTING test_sdk_compat.py:141; test_sdk_compat.py:160 |
| TC-GTW-004-01 | FUN-GTW-004 | HAPPY | routing config | cheapest/latency/pinned/unknown | 1) each strategy resolves; 2) unknown → default cheapest; 3) stale pin → 404 at validate; 4) assert `routing_decisions` row | decision audited | NEW (TEST-GAP unit `selector.py`) — indirect EXISTING test_routing_budgets_p2.py:47; test_live_gateway_audit.py:174 |
| TC-GTW-004-02 | FUN-GTW-004 | NEW | — | — | Unit: rank/filter/audit in isolation incl. stale-pin 404 | deterministic tie-break pinned | NEW (Part 8) |
| TC-GTW-005-01 | FUN-GTW-005 | HAPPY | pools configured | estimated cost | 1) reserve → `budget_holds` row + Valkey reservation; 2) over-budget → 402/429 fail-fast; 3) estimate≪actual settles by drawing extra; 4) stale holds swept | NULL-when-unpriced, never 0; overspend impossible | EXISTING test_routing_budgets_p2.py:204; public_gateway/test_limits.py:160; test_org_spend_cap.py:69 |
| TC-GTW-006-01 | FUN-GTW-006 | SEC | policies assigned | malicious prompt; down evaluator | 1) match → block/redact; 2) bridge down → fail-CLOSED; 3) assert `guardrail_triggers` row | `policy_allows_pre` gates; block → 403/423 | EXISTING test_audit_guardrails.py:110; test_external_gateway_guardrails.py:48 |
| TC-GTW-007-01 | FUN-GTW-007 | HAPPY | breaker closed; stub S2 | chat request | 1) pre-bytes fail → retry ×3 backoff 0.2→2.0s; 2) mid-stream fail → partial, NO retry; 3) breaker open → 503 fast-fail; 4) 30s → half-open probe | BUG-6: never post-bytes retry | EXISTING test_reliability_p2b.py:96; test_reliability_p2b.py:126 |
| TC-GTW-008-01 | FUN-GTW-008 | HAPPY | provider usage / missing usage | UsageTokens; absent usage | 1) cache_read/write + reasoning split priced; 2) repo wins per-field; 3) missing → heuristic; unpriced → NULL never 0; 4) Decimal parity vs Rust oracle | `CostBreakdown` exact | EXISTING test_intelligence.py:117; test_cost_estimator.py:131 |
| TC-GTW-009-01 | FUN-GTW-009 | HAPPY | hold exists | actual cost | 1) hold SETTLED; 2) atomic micros buckets INC (daily/monthly/model/org); 3) `budget_events` rows; 4) settle failure → logged, request still 200; 5) 2 concurrent → one 429 | best-effort settle never fails request | EXISTING test_org_spend_cap.py:113; test_request_logs.py:10 |
| TC-GTW-010-01 | FUN-GTW-010 | HAPPY | — | any outcome incl. invalid entry | 1) success/fail/cancel → ledger row each plane; 2) invalid entry → dropped+logged, no raise; 3) hourly rollup aggregates; 4) SUMs reconcile across ledgers | dual ledger + rollup; export path | EXISTING test_streaming_usage.py:269; test_observability_ledger.py:369; s1_outbox/test_outbox.py:36 |
| TC-GTW-011-01 | FUN-GTW-011 | HAPPY | resolution settings | prompt+completion | 1) settings→key-target→override precedence; 2) queue-full → drop+metric, never block; 3) retention-none → metadata only, payload dropped | hierarchy pinned; PII redacted | EXISTING test_prompt_logging.py:95; test_prompt_logging_hierarchy.py:91; test_prompt_logging_queue.py:44 |
| TC-GTW-012-01 | FUN-GTW-012 | NEG | — | over-budget / rate-hit / policy-deny | 1) each → 402 + overbudget flag / 429 + Retry-After / 403 via `_denied_result:203` | stable codes asserted | EXISTING public_gateway/test_limits.py:67; test_audit_ratelimit.py:168 |

### FUN-ADP (8)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-ADP-001-01 | FUN-ADP-001 | HAPPY | OpenAI provider row | chat/stream/embed/image/audio/video | 1) each surface via adapter; 2) per-type timeouts; 3) errors → ProviderError family | SDK-compat passes | EXISTING test_openai_tool_calls.py:129; test_sdk_compat.py:65 |
| TC-ADP-002-01 | FUN-ADP-002 | HAPPY | Anthropic provider row | chat+stream | 1) usage tiers extracted; 2) tool deltas accumulate | streaming parity | EXISTING test_anthropic_tool_use.py:72; test_anthropic_tool_streaming.py:101 |
| TC-ADP-003-01 | FUN-ADP-003 | HAPPY | Gemini provider row | chat/stream | 1) longer timeouts honored; 2) cached/thought tokens captured | suite passes | EXISTING test_caching_gemini.py:30 |
| TC-ADP-004-01 | FUN-ADP-004 | HAPPY | Bedrock row + region | chat/stream | 1) SigV4 signed; 2) Converse tool mapping; 3) longest timeouts (cold inference) | bedrock + tools suites | EXISTING test_bedrock_tools.py:81; test_caching_bedrock_payload.py:67 |
| TC-ADP-005-01 | FUN-ADP-005 | HAPPY | — | provider payloads | 1) thinking mappers per provider; 2) SSE helpers shape; 3) ValidationError on bad shape | cross-reasoning matrix | EXISTING test_cross_reasoning_provider.py:243; test_reasoning.py:66 |
| TC-ADP-006-01 | FUN-ADP-006 | HAPPY | raw provider usage | usage blocks | 1) map to UsageTokens incl. cache tiers + reasoning; 2) absent → estimator fallback | no throw | EXISTING test_caching.py:25; test_caching_external_plan.py:109 |
| TC-ADP-007-01 | FUN-ADP-007 | HAPPY | — | OpenAI↔Anthropic↔Responses bodies | 1) translate to UnifiedRequest; 2) bad shape → 422; 3) tools + reasoning round-trip | lossless incl. media parts | EXISTING public_gateway/test_translation.py:27; test_openai_responses_tools.py:66 |
| TC-ADP-008-01 | FUN-ADP-008 | HAPPY | creds | valid/invalid creds | 1) valid → latency verdict; 2) invalid → 502 with `sanitize_validation_message`; 3) probe cached incl. failures | no secret material in payload or Valkey | EXISTING test_discovery.py:30; test_validation_matrix.py:85 |

### FUN-PRV (12)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-PRV-001-01 | FUN-PRV-001 | HAPPY | org scope, owner/admin | type+label+creds | 1) create → 201; 2) dup → 409; 3) assert ciphertext-only in DB | Fernet-encrypted | EXISTING test_providers.py:15; test_providers.py:22 |
| TC-PRV-002-01 | FUN-PRV-002 | SEC | 2 users | other user's id | 1) get/list → masked creds; 2) cross-user → 404 | secrets never rendered | EXISTING test_providers.py:22 |
| TC-PRV-003-01 | FUN-PRV-003 | HAPPY | owner | patch + cred rotation | 1) patch → 200; 2) label clash → 409; 3) rotation invalidates validation cache | atomic | EXISTING test_provider_lifecycle.py |
| TC-PRV-004-01 | FUN-PRV-004 | HAPPY | provider + models | delete | 1) DELETE → 204; 2) assert no orphaned model rows | registry-resolved | EXISTING test_provider_lifecycle.py:20 |
| TC-PRV-005-01 | FUN-PRV-005 | HAPPY | creds, no persist | draft validate | 1) valid/invalid verdict; 2) assert zero DB rows | safe onboarding trial | EXISTING test_discovery.py:30; test_wizard.py:44 |
| TC-PRV-006-01 | FUN-PRV-006 | HAPPY | provider exists | discovery ref | 1) register → 201; 2) immediately resolvable | model row created | EXISTING test_discovery.py:114 |
| TC-PRV-007-01 | FUN-PRV-007 | HAPPY | stored provider | re-check | 1) valid+latency or scrubbed 502 | no secret leak | EXISTING test_validation_matrix.py:85 |
| TC-PRV-008-01 | FUN-PRV-008 | HAPPY | creds | discover | 1) model list; 2) vendor failure → 502 | feeds 006 + FUN-MDL-004 | EXISTING test_discovery.py:46 |
| TC-PRV-009-01 | FUN-PRV-009 | SEC | owner | security view | 1) GET posture → 200; 2) assert no secret material; 3) non-owner → 404 | posture incl. egress/audit | NEW (TEST-GAP dedicated) — indirect EXISTING test_live_sec_reliability_org.py:243 |
| TC-PRV-009-02 | FUN-PRV-009 | NEW | — | — | Dedicated unit: posture shape, secret scrub, breaker describe embedded | — | NEW (Part 8) |
| TC-PRV-010-01 | FUN-PRV-010 | HAPPY | owner | reliability view | 1) GET → 200 incl. breaker `describe:247`; 2) thresholds visible | open circuits visible | NEW (TEST-GAP dedicated) — indirect EXISTING test_reliability_p2b.py:51 |
| TC-PRV-010-02 | FUN-PRV-010 | NEW | — | — | Dedicated unit: breaker states reflected (closed/open/half-open) | — | NEW (Part 8) |
| TC-PRV-011-01 | FUN-PRV-011 | SEC | 2 orgs | org provider twin CRUD | 1) full twin under /orgs/{oid}/providers; 2) cross-org → 404 | BYOK isolation | EXISTING test_org_provider_models.py:87; test_scope_isolation.py:237 |
| TC-PRV-012-01 | FUN-PRV-012 | HAPPY | probe executed | fingerprint | 1) hit skips vendor; 2) failure cached (no hammering); 3) assert no secret bytes in keys/values (`probe_cache_key` sha-fingerprint) | tolerant: Valkey down → uncached, never 500 | NEW (TEST-GAP unit) — indirect EXISTING s2_contract/test_probe_contract.py:24 |
| TC-PRV-012-02 | FUN-PRV-012 | NEW | — | — | Dedicated unit: failure caching + secret-free key proof | — | NEW (Part 8) |

### FUN-MDL (5)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-MDL-001-01 | FUN-MDL-001 | HAPPY | provider exists | model + capability flags | 1) CRUD 200/201/204; 2) flags observed by B11 gate (text-only rejects image 422) | capability gate live | EXISTING test_org_models.py:87; test_analytics_models.py:8 |
| TC-MDL-002-01 | FUN-MDL-002 | HAPPY | synced catalog | slug | 1) catalog/templates/stats 200; 2) unknown slug → 404; 3) template → wizard prefill | empty (not error) pre-sync | EXISTING test_catalog_template.py:97; test_provider_catalog.py:117 |
| TC-MDL-003-01 | FUN-MDL-003 | HAPPY | sources configured | manual trigger | 1) trigger sync; 2) partial vendor failure → run DEGRADED, boot never blocked; 3) sync-run rows + history | TTL ≫ run (`constants.py:33`) | EXISTING test_model_repository.py:112 |
| TC-MDL-004-01 | FUN-MDL-004 | HAPPY | synced/missing rows | label | 1) known → CanonicalDetail + pricing pin; 2) unknown → 404 path → estimator fallback, never throw | Valkey `repository_*` cached | EXISTING test_model_canonical_catalog.py:107 |
| TC-MDL-005-01 | FUN-MDL-005 | HAPPY | owner | embd model key | 1) CRUD + GET /default + POST /{key}/test; 2) unknown → 404; 3) sidecar down → 502 | ingest resolves default | EXISTING test_embedding_models_owner.py:74; test_embedding_models_probe.py:49 |

### FUN-GEN (6) + API-GEN (2)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-GEN-001-01 | FUN-GEN-001 | HAPPY | owned conversation, no active gen | model+messages | 1) start → 201 QUEUED/RUNNING; 2) second start → 409; 3) concurrent starts → exactly one winner | `generation_runs` + Valkey state | EXISTING test_generations.py:98; test_generations.py:241 |
| TC-GEN-002-01 | FUN-GEN-002 | HAPPY | running gen | cancel flag mid-stream | 1) stream chunks; 2) cancel → `_finish_cancelled` persists partial as CANCELLED; 3) thinking blocks observed with duration | cancel never loses committed tokens | EXISTING test_generations.py:157 |
| TC-GEN-002-02 | FUN-GEN-002 | INT | running gen | provider mid-stream failure | 1) kill provider mid-stream → StreamInterrupted → FAILED + partial persist | hooks never break finish | EXISTING test_generations.py:266 |
| TC-GEN-003-01 | FUN-GEN-003 | HAPPY | finished task | result/error | 1) `save_terminal` once; 2) double-finish attempt → single row; 3) hook (price/promptlog/guardrail) failure → still completes | exactly-once terminal; `_cache_clear_state` | EXISTING test_generations.py:98 |
| TC-GEN-004-01 | FUN-GEN-004 | HAPPY | message owned | edit/regenerate | 1) edit → sibling version; 2) tree/path reflect; 3) concurrent regen → 409 | non-destructive versions | EXISTING test_concurrent_branch_regeneration.py:77; test_conversation_tree_versions.py:73 |
| TC-GEN-005-01 | FUN-GEN-005 | HAPPY | long thread | forced flag | 1) manual 202 CompactResponse; 2) below threshold → 422; 3) active gen → 409; 4) model failure → 502 single-retry; 5) auto vs manual race → exactly once | cross-branch compact; gaps audited | EXISTING test_compaction.py:174; test_compaction_gaps.py:406; test_cross_branch_compact.py:706 |
| TC-GEN-006-01 | FUN-GEN-006 | HAPPY | any state | conversation id | 1) totals = historical + live merged by generation_id | no double count | EXISTING test_request_logs.py:52 |
| TC-AGEN-001-01 | API-GEN-001 | HAPPY | session or chat key | per-endpoint bodies | 1) exercise 8 endpoints (keys/models/chat/stream/reattach/cancel/status/by-client); 2) cancel cooperative; 3) by-client unknown → 404 | `streamChat/cancelGeneration/getGenerationByClientKey` wired | EXISTING test_gateway.py:34; test_chat_keys.py:154 |
| TC-AGEN-002-01 | API-GEN-002 | HAPPY | messages owned | ids | 1) exercise 9 endpoints; 2) history + version pagers | 404/409 surfaced | EXISTING test_message_history.py:77; test_conversation_tree_versions.py:73 |

### SEC-KEY (5)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-KEY-001-01 | SEC-KEY-001 | HAPPY | org member owner/admin | policy body | 1) create → 201 `KeyCreated` raw once; 2) list/get → masked, raw unrecoverable; 3) hash stored | raw-once; ctx compiled | EXISTING keys/test_api_keys.py:39 |
| TC-KEY-001-02 | SEC-KEY-001 | SEC | signup | — | 1) signup provisions one primary + default; 2) repeated ensure idempotent; 3) concurrent ensure single primary | lifecycle exact | EXISTING keys/test_primary_default_lifecycle.py:102; keys/test_primary_default_lifecycle.py:116; keys/test_primary_default_lifecycle.py:125 |
| TC-KEY-002-01 | SEC-KEY-002 | HAPPY | key exists | rotate/delete | 1) rotate → 201 new secret; 2) old → 401 immediately (tombstone beats cache); 3) rotation abuse → 429; 4) `last_used` stamps only on success, never on fail/cancel | cache-tombstone race → deny | EXISTING keys/test_api_keys.py:73; keys/test_key_usage_stamps.py:75; keys/test_key_usage_stamps.py:260 |
| TC-KEY-003-01 | SEC-KEY-003 | HAPPY | owner/admin | policy/IP/model/routing bodies | 1) PUT/PATCH apply; 2) decisions list readable; 3) narrowed key denied at each gate with correct code | least-privilege per key | EXISTING keys/test_api_keys.py:115; keys/test_api_keys.py:151 |
| TC-KEY-004-01 | SEC-KEY-004 | SEC | org role | org key CRUD | 1) CRUD under org twin; 2) suspend member → key 401/404 | `_assignee_active` revokes | EXISTING test_organizations.py:256; test_org_phase_b.py:95 |
| TC-KEY-005-01 | SEC-KEY-005 | HAPPY | session user | key_id | 1) `chat_key_context` → `enforce_chat_policy` → `reconcile_chat_usage`; 2) Valkey down → `postgres_spend` fallback; 3) expired/revoked/disabled → denied; 4) model outside allow-list → 403 | edge suites pass | EXISTING test_chat_keys.py:59; test_chat_keys.py:165; test_chat_keys_edge.py:158 |

### FUN-BUD (4)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-BUD-001-01 | FUN-BUD-001 | HAPPY | admin | pool body | 1) CRUD 201/200/204; 2) bad window → 422; 3) `usd_to_micros` exact (no float drift) | windows + balance | EXISTING test_routing_budgets_p2.py:204 |
| TC-BUD-002-01 | FUN-BUD-002 | HAPPY | estimate present | hold lifecycle | 1) create/acquire → settle/refund; 2) expired → `reconcile_expired` refunds; 3) terminal purges; 4) no traffic needed | holds 5m sweep | EXISTING test_retention_sweeps_p1.py:88 |
| TC-BUD-003-01 | FUN-BUD-003 | HAPPY | pool exists | events | 1) every balance change appends immutable event; 2) reset recorded; 3) history survives resets | append-only | EXISTING test_routing_budgets_p2.py (matrix B-events) |
| TC-BUD-004-01 | FUN-BUD-004 | HAPPY | org manager | budget patch | 1) GET/PATCH org budget; 2) cap enforced in pipeline; 3) concurrent burst cannot overspend | org-level cap | EXISTING public_gateway/test_org_spend_cap.py:69; public_gateway/test_org_spend_cap.py:113 |

### FUN-GRD (8)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-GRD-001-01 | FUN-GRD-001 | HAPPY | admin, org scope | policy/rules/evaluator bodies | 1) 21 endpoints CRUD; 2) template→policy; 3) clone/enable/disable; 4) dry-run test → no trigger rows | safe tuning | EXISTING test_guardrails_policies.py:20; test_guardrail_activation.py:49 |
| TC-GRD-002-01 | FUN-GRD-002 | HAPPY | — | prompt/output text | 1) secrets/PII/injection/tool-action/unsafe vectors → findings (category,severity,confidence); 2) never raises; 3) Py/Rust parity via differential | pure function | EXISTING test_guardrails_engines.py:31; test_guardrail_tool_actions.py:61; rust differential.rs:174 |
| TC-GRD-003-01 | FUN-GRD-003 | HAPPY | policies assigned | text + policy | 1) ordered evaluators → worst severity/action wins; 2) stage gated; 3) evaluator timeout 12s (`enforcement.py:333`) → fail-closed; 4) trigger row on match | global-vs-key scope passes | EXISTING test_guardrails_engines.py:58; test_guardrails_global_key_scope.py:67 |
| TC-GRD-004-01 | FUN-GRD-004 | INT | laya down | chat request | 1) chat succeeds with laya down; 2) deterministic still enforced; 3) warmup preload; 4) MODEL_VERSION pin | skippable, never blocking | EXISTING test_guardrails_engines.py:183; laya/tests + eval |
| TC-GRD-005-01 | FUN-GRD-005 | HAPPY | escalation needed | excerpt | 1) `_needs_escalation` gate; 2) truncated excerpt; 3) model-ref pinning; 4) trigger persisted | second opinion | EXISTING test_guardrails_llm_escalation_persist.py:29; test_guardrails_llm_model_ref.py:40 |
| TC-GRD-006-01 | FUN-GRD-006 | HAPPY | creds configured | evaluator config | 1) validate; 2) `_looks_like_blocked_literal` guard; 3) 502 mapped scrubbed | no secret leak | EXISTING test_guardrails_openai_moderation.py:72 |
| TC-GRD-007-01 | FUN-GRD-007 | HAPPY | triggers exist | filters + cursor | 1) GET /triggers + /{id}; 2) excerpts truncated, no full prompt leak | inbox readable | EXISTING test_guardrails_trigger_excerpts.py:31 |
| TC-GRD-008-01 | FUN-GRD-008 | HAPPY | block event | trigger | 1) notification best-effort; 2) repeats suppressed in window; 3) never raises | dedup window | EXISTING test_guardrails_notify_repeat.py:41 |

### FUN-KB (9) + INT-KB (1)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-KB-001-01 | FUN-KB-001 | HAPPY | owner, org scope | KB body | 1) CRUD 201/200/204; 2) default retrieval config seeded; 3) get/patch config | — | EXISTING test_kb_phase4.py:49; test_kb_p4_services.py:48 |
| TC-KB-002-01 | FUN-KB-002 | HAPPY | KB exists | pdf/md/txt/images multipart | 1) valid → 201 + job id; 2) unsupported → 422 `FileNotSupportedError`; 3) oversize → 413; 4) sidecar 503 → job FAILED + bounded retry; 5) idempotent replay (same key → same job) | Qdrant points + `kb_chunk_embeddings` | EXISTING test_kb_p4w_retrieve_ingest.py:66; test_raster_p0.py:134; test_kb_p4_services.py:87 |
| TC-KB-003-01 | FUN-KB-003 | HAPPY | docs exist | top_k (bad → 422) | 1) reindex → 202; 2) retrieve-test → hits + `_ms` latency | refreshed vectors | EXISTING test_kb_p4w_retrieve_ingest.py:66 |
| TC-KB-004-01 | FUN-KB-004 | HAPPY | target model ready | migration commands | 1) start → dual-write; 2) cutover flips read key; 3) rollback one update; 4) mid-state resumable; 5) retire cleans | zero-downtime swap | EXISTING test_kb_phase4.py:207 |
| TC-KB-005-01 | FUN-KB-005 | HAPPY | KB bound to agent/key | query + filters | 1) top-k → context + citations; 2) `attribute_usage` splits usage; 3) `validate_filters` gates; 4) empty retrieval → empty context, chat continues | never blocks chat | EXISTING test_rag_local_pipeline.py:247; test_rag_local_verify.py:234; test_live_bge_rag.py:190 (LIVE-ONLY) |
| TC-KB-006-01 | FUN-KB-006 | HAPPY | retention due / DSR | sweep/purge | 1) deletes vectors+rows; 2) `purge_audit_log` row; 3) counts reported | erasure cascades | EXISTING test_retention_sweeps_p1.py:148; test_privacy_dsr.py:24 |
| TC-KB-007-01 | FUN-KB-007 | HAPPY | messages written | q + filters | 1) SearchResponse rank+snippet+filters; 2) GET /status; 3) delete invalidates (`_invalidate`) | FTS synced on write | EXISTING test_search.py:28 |
| TC-KB-008-01 | FUN-KB-008 | HAPPY | dataset present | dataset | 1) recall@k over fixtures; 2) deterministic | quality signal | EXISTING test_kb_phase4.py (eval path); test_implemented_unverified_pin.py:318 |
| TC-KB-009-01 | FUN-KB-009 | HAPPY | generations exist | message id | 1) history → versions + run lineage; 2) unknown → 404 | audit/debug reads | EXISTING test_message_history.py:77 |
| TC-IKB-001-01 | INT-KB-001 | INT | sidecars reachable/degraded | document bytes | 1) scanned→ocr, text→chunk→embd; 2) sidecar 503 → bounded retry; 3) RAG degrades (keyword fallback), never blocks chat | modality routing + timeout bounds | EXISTING test_kb_timeouts.py:23; test_ocr_e2e_live_verify.py:257 |

### FUN-AGT (9) + INT-MCP (2)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-AGT-001-01 | FUN-AGT-001 | HAPPY | owner, org scope | agent config | 1) 17 endpoints; 2) publish/rollback/archive; 3) grants listed per agent; 4) version history round-trips | release control | EXISTING test_agents_phase5.py:63 |
| TC-AGT-002-01 | FUN-AGT-002 | SEC | grant/no-grant users | invoke + run reads | 1) ungranted invoke → 403; 2) run reads scoped to grant | every step checked | EXISTING test_agents_phase5.py:168; test_scope_isolation.py |
| TC-AGT-003-01 | FUN-AGT-003 | HAPPY | published agent + grants | invoke + idempotency key | 1) 202 RunOut; 2) dup key → same run; 3) 402 cap / 403 grant / 409 active; 4) test-run sandbox | exactly-once invoke | EXISTING test_agent_runs_p5b.py:305 |
| TC-AGT-004-01 | FUN-AGT-004 | HAPPY | queued run | — | 1) think→tool→observe→finish bounded (10 steps / 10 tools / $1.00 / 300s per `executor.py:48-51`); 2) cost-over stop; 3) org-exit stop; 4) stuck runs reaped (`recover_run`) | runaway always terminates | EXISTING test_agent_runs_p5b.py:175; test_agent_runs_p5b.py:192; test_agent_runs_p5b.py:208; test_agent_runs_p5b.py:222 |
| TC-AGT-005-01 | FUN-AGT-005 | HAPPY | binding requires_approval | risky tool call | 1) parks for decision; 2) approve → executes; 3) reject → never executes; 4) list/get approvals | human-in-loop | EXISTING test_agent_runs_p5b.py:341 |
| TC-AGT-006-01 | FUN-AGT-006 | HAPPY | active/stuck run | run id | 1) cancel → terminal; 2) cancel terminal → idempotent same; 3) recover reaps orphans | cooperative + idempotent | EXISTING test_agent_runs_p5b.py:238 |
| TC-AGT-007-01 | FUN-AGT-007 | HAPPY | credential bound + org member | args | 1) `validate_args` → credential → org check → invoke → audit; 2) schema fail → 422; 3) tool down → 502; 4) audit carries hash only | full trail | EXISTING test_tools_p5c.py:153; test_cross_tools_compact.py:180 |
| TC-AGT-008-01 | FUN-AGT-008 | SEC | approval-required tool | invocation w/o decision | 1) attempt direct invoke; 2) security screen refuses; 3) parked run holds with zero side effects | no path executes undecided | EXISTING test_tools_p5c.py:128; test_agent_runs_p5b.py:341 |
| TC-AGT-009-01 | FUN-AGT-009 | SEC | org scope, owner | secret value | 1) CRUD + rotate + versions; 2) masked reads; 3) every resolve writes access event; 4) resolve-without-event is a bug | access audit | NEW (TEST-GAP dedicated) — indirect EXISTING test_agents_phase5.py:251; s2_contract/test_credential_broker.py:123 |
| TC-AGT-009-02 | FUN-AGT-009 | NEW | — | — | Dedicated unit: resolve→access-event write; masked reads; rotation versions | — | NEW (Part 8) |
| TC-MCP-001-01 | INT-MCP-001 | HAPPY | owner; server reachable | MCP server config | 1) CRUD; 2) POST /{sid}/discover → candidates; 3) bad server → 502 | HTTP/SSE transports | EXISTING test_tools_p5c.py:249; test_live_mcp_verify.py:104 (LIVE-ONLY) |
| TC-MCP-002-01 | INT-MCP-002 | SEC | egress configured | tool URL (rebind attack) | 1) DNS-rebinding URL → blocked; 2) redirect re-pins per host; 3) outage → fail-closed | pinned-DNS proxy | EXISTING test_tool_dns_pinning.py:18 |

### FUN-OBS (9)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-OBS-001-01 | FUN-OBS-001 | HAPPY | version exists | template + vars | 1) 17 endpoints; 2) render pure (missing-var → 422); 3) test/compare billed via gateway; 4) publish/rollback/archive; 5) agent slots | billed + reconciled | EXISTING test_prompts_phase3.py:41; test_prompts_phase3_fixes.py:35; test_implemented_unverified_pin.py:89 |
| TC-OBS-002-01 | FUN-OBS-002 | HAPPY | admin configured | scope keys | 1) settings→key-target→override precedence matrix; 2) org mandatory cannot be overridden | deterministic resolution | EXISTING test_prompt_logging_hierarchy.py:91; test_prompt_logging_key_targets.py:68; test_audit_promptlog.py:84 |
| TC-OBS-003-01 | FUN-OBS-003 | HAPPY | logs exist | filters | 1) cursor pages `X-Next-Cursor`; 2) detail/delete/purge/export/retention; 3) retention-none keeps metadata | acceptance + gaps + spans pass | EXISTING test_prompt_logging_acceptance.py:130; test_prompt_logging_gaps.py:117; test_prompt_logging_spans.py:48 |
| TC-OBS-004-01 | FUN-OBS-004 | SEC | traced request | trace id + scope | 1) detail 200 agent-scoped; 2) `sanitize_span` strips secrets; 3) cross-agent → denied; 4) inspector read path | no secret in spans | EXISTING test_traces_agent_scope_p1.py:43; test_tracing_p6.py:39 |
| TC-OBS-005-01 | FUN-OBS-005 | HAPPY | message exists, owner | score body | 1) POST/GET/DELETE + rewrite; 2) frontend ScoresPanel wired (`promptLogs.ts:591,599,610`) — NOT a dead end | scoped ratings | EXISTING test_observability_scores.py:124 |
| TC-OBS-006-01 | FUN-OBS-006 | HAPPY | dataset items | run config | 1) run QUEUED → worker picks → gateway calls per item → metrics; 2) compare + failures analysis | worker queue race-safe | EXISTING test_evals_p6.py:28; test_evals_worker_p1.py:85 |
| TC-OBS-007-01 | FUN-OBS-007 | HAPPY | owner | run config | 1) POST 201; 2) list newest-first cursor; 3) DELETE 204; 4) thin samples flagged | timed runs | EXISTING test_benchmark_runs.py:43 |
| TC-OBS-008-01 | FUN-OBS-008 | HAPPY | logs exist | cursor + filters | 1) pages + summary totals + `by_provider`; 2) totals reconcile with analytics | transparency reads | EXISTING test_request_logs.py:10; test_observability_ledger.py:136 |
| TC-OBS-009-01 | FUN-OBS-009 | HAPPY | data exists | filters + format | 1) download + `Content-Disposition`; 2) huge → `X-Export-Truncated`; 3) `export_events` rows | honest truncation | EXISTING test_exports.py:33; test_observability_export.py:144 |

### FUN-ADM (4)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-ADM-001-01 | FUN-ADM-001 | SEC | platform admin / regular | all 13 reads + SSE | 1) as U → 403; 2) as A → 200 aggregates; 3) every read emits best-effort audit event that never raises; 4) aggregates seeded-sums exact | read-only, audited | EXISTING admin/test_admin_access.py:206; admin/test_admin_aggregation.py:175; admin/test_admin_privacy.py:150 |
| TC-ADM-001-02 | FUN-ADM-001 | NEW | — | — | Dedicated units for `services/admin/*` 16 files (aggregation math, scrub, rollup rebuild idempotency) — endpoint-covered today | — | NEW (Part 8; D11 nuance) |
| TC-ADM-002-01 | FUN-ADM-002 | HAPPY | platform admin | — | 1) GET /health/stream SSE as A → events; 2) as U → 403 terminal | ops feed | EXISTING admin/test_admin_live_health.py:130 |
| TC-ADM-003-01 | FUN-ADM-003 | HAPPY | data present/absent | window params (bad → 422) | 1) 9 platform + 8 key-scoped reads; 2) 30d defaults; 3) key twin scoped; 4) consistency across ledgers | dual-ledger SUMs | EXISTING test_analytics.py:76; test_analytics_consistency.py:107; analytics_api/test_analytics_api.py:196 |
| TC-ADM-004-01 | FUN-ADM-004 | HAPPY | authed | dataset + range | 1) CSV download; 2) huge → truncated flag | export | EXISTING test_analytics_consistency.py:107 |

### SEC-ORG (8)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-ORG-001-01 | SEC-ORG-001 | HAPPY | authenticated | org body | 1) create/list/get/patch; 2) roles owner/admin/member/suspended; 3) leave-last-owner blocked; 4) suspension revokes keys | matrix enforced in `guards.py` | EXISTING test_organizations.py:58; test_org_phase_b.py:95; test_teams.py:87 |
| TC-ORG-002-01 | SEC-ORG-002 | HAPPY | org admin | team body | 1) 7 endpoints; 2) member add/remove; 3) PUT .../sets attach; 4) dup name → 409 | teams + sets | EXISTING test_teams.py:87 |
| TC-ORG-003-01 | SEC-ORG-003 | HAPPY | set exists, admin | set body + assignments | 1) CRUD + clone; 2) assign member/team; 3) merge deterministic (team-set vs member-set) | precedence pinned | EXISTING test_org_phase_b.py (matrix B102) |
| TC-ORG-004-01 | SEC-ORG-004 | HAPPY | inviter role | email + token | 1) 10 endpoints; 2) preview OPEN; 3) expired → 410; 4) resend re-issues; 5) accept → membership (provision or link); 6) double-accept → single membership | races resolved by unique constraint | EXISTING test_org_invite_new_user.py:79; test_org_invite_new_user.py:310 |
| TC-ORG-005-01 | SEC-ORG-005 | HAPPY | authenticated user | org id | 1) join-request 4 endpoints; 2) dup → 409; 3) approve → membership | distinct from invites | EXISTING test_org_phase_b.py:228 |
| TC-ORG-006-01 | SEC-ORG-006 | HAPPY | admin | filters | 1) GET /{oid}/audit; 2) counters never raise | compliance reads | EXISTING test_audit_isolation.py:60; test_security_audit.py:68 |
| TC-ORG-007-01 | SEC-ORG-007 | SEC | 2 users, 2 orgs | foreign org ids | 1) every org-scoped read of foreign object → 404 (never 403); 2) uniform across queries | anti-enumeration oracle | EXISTING test_scope_isolation.py:160; test_audit_isolation.py:60 |
| TC-ORG-008-01 | SEC-ORG-008 | HAPPY | member / manager | org id | 1) 4 overview + 2 analytics; 2) search member-scoped; 3) analytics manager-only (403 otherwise) | panels scoped | EXISTING test_org_member_analytics.py:55 |

### FUN-PRIV (11)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-PRI-001-01 | FUN-PRIV-001 | HAPPY | authenticated | consent body | 1) GET/PUT consents; 2) regrant idempotent; 3) withdraw bumps version; 4) functional withdraw 422 where required | versioned records | EXISTING test_privacy_consents.py:14 |
| TC-PRI-002-01 | FUN-PRIV-002 | HAPPY | admin | retention policy | 1) GET/PUT; 2) zero-retention expires own scope only; 3) most-restrictive wins; 4) scheduler purges | sweeps | EXISTING test_privacy_retention.py:15; test_retention_sweeps_p1.py:37 |
| TC-PRI-003-01 | FUN-PRIV-003 | HAPPY | identity verified | DSR type (bad → 422) | 1) submit/get; 2) illegal transition → 422; 3) terminal immutable; 4) erasure cascades vectors+logs+objects + purge audit | state machine honored | EXISTING test_privacy_dsr.py:24 |
| TC-PRI-004-01 | FUN-PRIV-004 | HAPPY | verified | — | 1) GET /export → file; 2) scoped to user only, no secrets | portability | EXISTING test_privacy_dsr.py:112 |
| TC-PRI-005-01 | FUN-PRIV-005 | HAPPY | user | slug + accept | 1) list/get docs; 2) accept → 200; 3) doc update → reaccept-required; 4) dup → 409; 5) age-gate interplay | acceptance tracked | EXISTING test_legal_age.py:51; test_incidents_legal.py:143 |
| TC-PRI-006-01 | FUN-PRIV-006 | HAPPY | policy exists | policy body | 1) CRUD + GET /stale; 2) mixed admin/user reads | provider policies | EXISTING test_governance_policies.py:43 |
| TC-PRI-007-01 | FUN-PRIV-007 | HAPPY | none (intake open) | report body; appeal | 1) POST intake OPEN; 2) admin triage; 3) appeal once rule; 4) SSRF literals blocked | open intake, gated triage | EXISTING test_governance_abuse.py:47; test_audit_trustabuse.py:74 |
| TC-PRI-008-01 | FUN-PRIV-008 | HAPPY | none intake / admin triage | case bodies | 1) OPEN vuln/complaint/legal-contact + subprocessors list; 2) admin queues GET/PATCH; 3) intake burst rate-limited | 5 tables | EXISTING test_incidents_cases.py:80; test_incidents_cases.py:115 |
| TC-PRI-009-01 | FUN-PRIV-009 | SEC | admin | — | 1) audit list; 2) revoke-all; 3) KEK status → fingerprint only, never material | thin coverage, no leak | EXISTING test_security_audit.py:68 |
| TC-PRI-010-01 | FUN-PRIV-010 | HAPPY | verified; fresh auth for sensitive | per-endpoint bodies | 1) 9 endpoints; 2) password change vs set; 3) sessions list + revoke one/others; 4) stale auth → 403; 5) delete-request flow | self-service + gates | EXISTING test_settings.py:37; test_account_deletion.py:136 |
| TC-PRI-011-01 | FUN-PRIV-011 | HAPPY | user | — | 1) list + unread-count + mark one/all read; 2) counts exact | inbox | NEW (TEST-GAP dedicated; D6 downgrade) — indirect EXISTING test_organizations.py:185,303,330 |
| TC-PRI-011-02 | FUN-PRIV-011 | NEW | — | — | Dedicated: list/unread/read-all + counts + isolation | — | NEW (Part 8) |

### INT-SDC (9)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-SDC-001-01 | INT-SDC-001 | HAPPY | model loaded, token set | texts ≤ batch | 1) POST /v1/embeddings|/v1/embed|/v1/embed-image → 384-d normalized; 2) over `EMBD_MAX_BATCH_SIZE:32`/bytes → 413; 3) not-ready → 503; 4) bad token → 401 | stateless; caps enforced | EXISTING test_embd_exhaustive.py:169; test_embd_contract_drift.py:43 |
| TC-SDC-002-01 | INT-SDC-002 | SEC | service token | model id | 1) 4 admin routes; 2) non-allow-listed id → 403; 3) switch flips loaded model | allow-list gate | EXISTING test_embedding_service_mgmt.py:37 |
| TC-SDC-003-01 | INT-SDC-003 | HAPPY | — | — | 1) /health + /v1/health 200 open, no inference; 2) /ready 503 until loaded+timestamped | kube-safe probes | EXISTING embd/tests (health cases) |
| TC-SDC-004-01 | INT-SDC-004 | HAPPY | warmup ok, token set | image/pdf bytes | 1) POST /v1/extract → text+boxes+conf; 2) empty → 422; 3) pre-warmup/`OCR_CAPABILITY_CONFIRMED` unset → 503 | CPU PP-OCRv5 | EXISTING test_ocr_p05_live.py:135; test_ocr_exhaustive.py:215; test_ocr_client.py:30 |
| TC-SDC-005-01 | INT-SDC-005 | HAPPY | — | — | 1) GET /v1/models; 2) health pair; 3) auth mixed (health open) | ops reads | EXISTING ocr/tests |
| TC-SDC-006-01 | INT-SDC-006 | HAPPY | router loaded, authed | text+categories | 1) POST /evaluate → scores; 2) empty → 422; 3) unloaded → 503; 4) `MODEL_VERSION` pin | MoE signal | EXISTING laya/tests (4) + eval sweep |
| TC-SDC-007-01 | INT-SDC-007 | HAPPY | — | — | 1) version string; 2) /ready 503 until loaded | rollout gate | EXISTING laya/tests |
| TC-SDC-008-01 | INT-SDC-008 | SEC | admin | per-endpoint bodies | 1) 7 routes status/config/switch/download/models/downloads/benchmark; 2) sidecar error → 502 passthrough; 3) non-admin → 403 | single pane | EXISTING test_embedding_service_mgmt.py:37 |
| TC-SDC-009-01 | INT-SDC-009 | INT | sidecar up/down | document bytes | 1) sidecar preferred; 2) down → fallback path; 3) blocking extract surfaces 502 | modality routing | EXISTING test_ocr_e2e_live_verify.py:257; test_ocr_client.py:30 |

### INT-SVC (10)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-SVC-001-01 | INT-SVC-001 | SEC | `INTERNAL_SERVICE_TOKEN` + identity | key material | 1) GET/POST /internal/v1/key-context → context; 2) POST /credential-mint → scoped credential; 3) bad token/identity → 401/403 | SVC-only seam | EXISTING s1_boundary/test_s3_internal.py:75 |
| TC-SVC-002-01 | INT-SVC-002 | HAPPY | SVC identity | amounts | 1) spend-snapshot/reserve/settle/refund; 2) SLO breach → caller 503/502, never silent | 50ms SLO (`live.rs:46`) | EXISTING s1_boundary/test_s3_internal.py:122 |
| TC-SVC-003-01 | INT-SVC-003 | HAPPY | SVC identity | ids/labels | 1) provider-entry/model-entry/pricing-snapshot; 2) unknown → 404 (never throw at gateway) | resolve via seam (cutover) | EXISTING s2_contract/test_invoke_contract.py:33 |
| TC-SVC-004-01 | INT-SVC-004 | HAPPY | outcome known | ledger entry | 1) POST /ledger-append; 2) `append_best_effort` swallows; 3) relay delivers; 4) poison → parked + alerted, never lost | outbox truth | EXISTING s1_outbox/test_outbox.py:36 |
| TC-SVC-005-01 | INT-SVC-005 | INT | SVC identity | text + policy view | 1) POST /guardrail-eval; 2) Rust pre/post hooks; 3) blocked-post recorded, never downgraded (`:598`) | parity | EXISTING rust differential.rs:174; test_external_gateway_guardrails.py:48 |
| TC-SVC-006-01 | INT-SVC-006 | HAPPY | SVC identity | thread | 1) POST /summarize → summary; 2) failure → 502 + single retry | compaction seam | EXISTING test_compaction.py (matrix B-summarize) |
| TC-SVC-007-01 | INT-SVC-007 | HAPPY | `require_internal_auth` + identity | UnifiedProviderRequest | 1) non-stream verbatim `dispatch.call_endpoint`; 2) stream forwards SSE verbatim; 3) mid-stream → canonical `interrupted` envelope; 4) stream=true on non-chat → reject; 5) X-Request-ID echoed; 6) no raw tracebacks | no post-bytes retry | EXISTING s2_contract/test_invoke_contract.py:84; s2_contract/test_no_tables.py:26; test_services_boundary.py:33 |
| TC-SVC-008-01 | INT-SVC-008 | HAPPY | SVC identity | ProbeRequest (inline or ref) | 1) valid → models + cached; 2) invalid → 502 JSON (not throw); 3) Valkey down → uncached, never 500; 4) bad shape → 422; 5) exactly-one carrier | secret-free cache | EXISTING s2_contract/test_probe_contract.py:24; test_credential_broker.py:123 |
| TC-SVC-009-01 | INT-SVC-009 | SEC | env secrets set | Bearer/claims | 1) mismatch → 401; 2) split identity; 3) StubS2 vs ReqwestS2 in tests | zero-trust mesh | EXISTING s1_boundary/test_s3_ownership.py:134; rust tests/api.rs:217 |
| TC-SVC-010-01 | INT-SVC-010 | HAPPY | lifespan startup | — | 1) holds 5m / eval 5m / health 24h / rollup 1h / 5 daily ticks; 2) boot sweeps RUNNING→FAILED ×3 apps with reason; 3) 10s shutdown drain persists partial as FAILED | isolated ticks | EXISTING test_retention_sweeps_p1.py:171; test_prompt_logging_queue.py:44; test_evals_worker_p1.py:85 |
| TC-SVC-010-02 | INT-SVC-010 | NEW | — | — | Dedicated: scheduler failure isolation (one failing job never breaks boot or siblings) | — | NEW (Part 8) |

### INT-RST (6)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-RST-001-01 | INT-RST-001 | HAPPY | limits pass | OpenAI/Responses/Anthropic bodies | 1) each handler full pipeline; 2) reasoning preserved; 3) byte-exact SSE framing (45+110L vectors) | mirrors Py pipeline | EXISTING rust tests/api.rs:176; tests/api.rs:194; sse_bytes.rs:10; sse_formats.rs:28 |
| TC-RST-002-01 | INT-RST-002 | HAPPY | service JWT | chat body | 1) POST /api/v1/gateway/chat → same pipeline minus key-auth; 2) no identity → 401; 3) no images/videos | trusted entry | EXISTING rust tests/api.rs:176 |
| TC-RST-003-01 | INT-RST-003 | NEG | — | media body on Rust | 1) images/videos routes → 422 envelope (NOT 501; corrected D3) | Py remains media path | EXISTING rust tests/api.rs + error.rs:246 (unit pins 422) |
| TC-RST-004-01 | INT-RST-004 | HAPPY | — | key + body | 1) claim semantics 600s/24h/30s/128; 2) same hashes as Python; 3) 409 conflict; 4) replay identical | mixed-fleet safe | EXISTING rust differential.rs:207; differential.rs:220 |
| TC-RST-005-01 | INT-RST-005 | HAPPY | — | usage + prices | 1) oracle corpus parity incl. `py_money_str`; 2) pricing pin; 3) unpriced → NULL | Decimal compat | EXISTING rust costing_oracle.rs:15 |
| TC-RST-006-01 | INT-RST-006 | BOUND | header present/absent | deadline ms | 1) `x-deadline-ms` enforced; 2) breach → 504; 3) context propagated S2/S3/S4 | never hangs | EXISTING rust tests/api.rs:291 |

### UI (34) — service-level anchors; page-behavior TCs live in UI_UX_TEST_CASES.md

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-UI-SHL-001 | UI-SHL-001 | UI | cookies set/unset | — | 1) presence-cookie → getCurrentUser; 2) unauth non-bare → /login; 3) `deletion_scheduled_for` → DeletionWarningScreen | shell gates | EXISTING store/auth.test.ts:37 |
| TC-UI-SHL-002 | UI-SHL-002 | UI | authed | keys/clicks | 1) Ctrl+K palette lists nav+conversations; 2) 19 shortcuts fire; 3) offline banner role=alert; 4) contrast fills critical toasts | nav + toasts | EXISTING lib/__tests__/shortcuts.test.ts:22; lib/__tests__/notify.test.ts:25 |
| TC-UI-SHL-003 | UI-SHL-003 | UI | — | props | 1) disabled tokens; 2) combobox roles + aria-expanded | accessible primitives | EXISTING components/ui/__tests__/select.test.ts:15 |
| TC-UI-CHAT-001 | UI-CHAT-001 | UI | models+keys loaded | text/attachments/settings | 1) ready-gate blocks send until loaded; 2) Enter/Shift+Enter, `/`, Alt+R/X; 3) 25MB + max-count guards + XHR progress | fix banners, not silence | EXISTING chat/__tests__/capabilities.test.ts:50; chat/__tests__/reasoning.test.ts:11 |
| TC-UI-CHAT-002 | UI-CHAT-002 | UI | generation started | stream events | 1) deltas/meta/done/conflict callbacks; 2) AbortSignal stop; 3) 409 conflict-adopt; 4) 401 refresh-once | flow status pinned | EXISTING chat/__tests__/conversationFlowStatus.test.ts:15 |
| TC-UI-CHAT-003 | UI-CHAT-003 | UI | message content | markdown+parts | 1) citations/code/mermaid/html/think/tool-call render; 2) render-safe fallbacks | rich rendering | EXISTING __tests__/ResponseMarkdown.test.ts:6; __tests__/thinkBlocks.test.ts:5 |
| TC-UI-CHAT-004 | UI-CHAT-004 | UI | versions exist | ids | 1) sibling/children pagers; 2) history dialog; 3) tree/path/select | branch-aware | EXISTING __tests__/messageViewPager.test.ts:16 |
| TC-UI-CHAT-005 | UI-CHAT-005 | UI | conversation owned | ops bodies | 1) compact 409/422 surfaced; 2) share mint/disable/regenerate; 3) exports/search/benchmarks/media cards | per-op human copy | EXISTING chat/__tests__/compact.test.ts:25; chat/__tests__/publicSharePath.test.ts:34 |
| TC-UI-PRV-001 | UI-PRV-001 | UI | authed | provider/model bodies | 1) wizard draft-validate/discover/register; 2) empty/validating/discovery/error states | validation states | EXISTING providers/components/__tests__/capability-flags.test.ts:28; services/catalog.test.ts:30 |
| TC-UI-KEY-001 | UI-KEY-001 | UI | authed | key bodies | 1) KeyTable/KeyForm → RawKeyDialog once + acknowledged-close; 2) rotate/policy/routing/analytics; 3) double-submit disabled | secret once | EXISTING services/apiKeys.test.ts:57 |
| TC-UI-BUD-001 | UI-BUD-001 | UI | authed | pool body | 1) PoolForm inline validation; 2) PoolDetail events; 3) destructive delete confirm | validation inline | EXISTING services/budgets.test.ts:60 |
| TC-UI-GRD-001 | UI-GRD-001 | UI | admin | policy bodies | 1) form/wizard/template/triggers/key-attach; 2) test panel pass/block + latency; 3) evaluator revalidate | safe tuning | EXISTING guardrails/__tests__/guardrails.test.ts:76 |
| TC-UI-PRM-001 | UI-PRM-001 | UI | authed | template + vars | 1) CRUD + versions + playground; 2) missing-var hints | hints, not raw errors | EXISTING services/prompts.test.ts:11 |
| TC-UI-AGT-001 | UI-AGT-001 | UI | authed | agent/run bodies | 1) versions/grants/secrets/runs/approvals; 2) RunInspector SSE (unmount cleanup); 3) test-invoke idempotency key | timeline over SSE | EXISTING services/agents.test.ts:28; services/agentRuns.test.ts:23 |
| TC-UI-TOL-001 | UI-TOL-001 | UI | authed | tool/MCP bodies | 1) registry/credentials/approvals/discover; 2) 502-mapped copy | — | EXISTING services/tools.test.ts:27 |
| TC-UI-KB-001 | UI-KB-001 | UI | authed | files/query/config | 1) KB_ALLOWED_MIMES + 20MB + validateKbFile guard before upload; 2) job polling; 3) migration start/cutover/rollback/retire | guards before upload | EXISTING services/knowledge.test.ts:14 |
| TC-UI-MEM-001 | UI-MEM-001 | UI | authed | fact text | 1) scope tabs + filters + search; 2) correct-in-place; 3) recall preview; 4) dup → merge | versioning | EXISTING services/memory.test.ts:10 |
| TC-UI-EVL-001 | UI-EVL-001 | UI | authed | dataset/items/run | 1) bulk-add JSON errors inline; 2) terminal helpers | inline errors | EXISTING services/evals.test.ts:18 |
| TC-UI-TRC-001 | UI-TRC-001 | UI | authed | filters | 1) scope/status/latency/search + cursor pages; 2) span tree + waterfall | buildSpanTree | EXISTING services/traces.test.ts:13 |
| TC-UI-LOG-001 | UI-LOG-001 | UI | authed | filters | 1) panel + settings + overrides + retention + scores; 2) hierarchy pinned | destructive confirms | EXISTING prompt-logs/components/__tests__/loggingHierarchy.test.ts:23 |
| TC-UI-ANL-001 | UI-ANL-001 | UI | authed | range + org scope | 1) widgets + RangeSelector + org chip; 2) CSV with truncation notice | dashboards | EXISTING services/api.test.ts:28; admin/__tests__/format.test.ts:17 |
| TC-UI-ADM-001 | UI-ADM-001 | UI | platform admin | — | 1) 13 tabs; 2) SSE live health 60-sample 1s→10s backoff; 3) 403 → ForbiddenState terminal | per-section ErrorState retry | NEW (TEST-GAP page) — partial EXISTING admin/__tests__/format.test.ts:17 |
| TC-UI-ORG-001 | UI-ORG-001 | UI | member; role-gated | per-panel bodies | 1) settings/members/teams/sets/invites/providers/keys/budget/audit/analytics; 2) EmptyState/ErrorState | role-gated actions | EXISTING organizations/components/__tests__/memberAnalytics.test.ts:5 |
| TC-UI-SET-001 | UI-SET-001 | UI | authed | per-card bodies | 1) password vs provider card; 2) sessions revoke; 3) DSR + export; 4) stale-auth 403 surfaced | server-synced prefs | EXISTING lib/__tests__/authProvider.test.ts:5; lib/__tests__/password.test.ts:5 |
| TC-UI-AUTH-001 | UI-AUTH-001 | UI | none | credentials/tokens | 1) login/signup/verify/OAuth/forgot/reset; 2) enumeration-safe copies; 3) 401 refresh-once then reset(); 4) logout wipes except theme/accent | AuthCard flows | EXISTING store/auth.test.ts:37; lib/__tests__/errors.test.ts:6 |
| TC-UI-SHR-001 | UI-SHR-001 | UI | share active/revoked | token | 1) read-only view; 2) no composer/auth; 3) invalid → empty | token-scoped | EXISTING share/[token]/__tests__/publicShare.test.ts:20; backend test_cross_share_usage.py:303 |
| TC-UI-DOC-001 | UI-DOC-001 | UI | none | — | 1) index + auth/OpenAI/Anthropic/advanced render without backend; 2) copy buttons | static by design | NEW (TEST-GAP; static content, no test) |
| TC-UI-LEG-001 | UI-LEG-001 | UI | public/user | accept + disclosure | 1) legal list/viewer + accept; 2) trust hub + disclosure → receipt | intake wired | EXISTING services/trust.test.ts:20 |
| TC-UI-NOT-001 | UI-NOT-001 | UI | authed | filter | 1) list + unread filter + mark one/all; 2) empty + retry | inbox | NEW (TEST-GAP; no notifications test file) |
| TC-UI-HLT-001 | UI-HLT-001 | UI | none | — | 1) StatusCards Next ok; 2) backend down → degraded card, not throw | SSR BACKEND_URL | NEW (TEST-GAP page; backend test_health.py:10 covers API) |
| TC-UI-A11Y-001 | UI-A11Y-001 | UI | — | keys | 1) 19 shortcuts; 2) Esc closes drawers/modals/mobile sidebar (focus to left-sidebar); 3) composer keys; 4) ModelSelectorMenu keyboard note carried | full keyboard operation | EXISTING lib/__tests__/shortcuts.test.ts:22 |
| TC-UI-A11Y-002 | UI-A11Y-002 | UI | — | — | 1) skip link + landmarks + labels + live regions; 2) contrast solid fills; 3) reduced-motion kill switches; 4) gaps carried: (a) chart tooltip hover-only, (b) dropzone toast-only | accessible tree | EXISTING lib/__tests__/notify.test.ts:25; lib/__tests__/accent.test.ts:12 |
| TC-UI-A11Y-003 | UI-A11Y-003 | UI | — | viewport | 1) grids collapse; 2) off-canvas sidebar; 3) tables scroll; 4) dialogs fit | static-only | NEW (TEST-GAP; static observation) |
| TC-UI-ERR-001 | UI-ERR-001 | UI | any failure | error payloads | 1) 9 route error.tsx + not-found; 2) toastApiError + retry when retryable; 3) 429 Retry-After parsed; 4) FALLBACK_MESSAGES 403/404/409/422 | retry UI, never stacks | EXISTING lib/__tests__/errors.test.ts:6; services/api.test.ts:28 |

### DB (12)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-DB-IDN-001 | DB-IDN-001 | HAPPY | migrated head `1cc5e1d21232` | DDL/auth flows | 1) users unique email + hash; 2) reset tokens hashed single-use; 3) sessions ONLY Valkey `session:{id}`/`user_sessions:{uid}` (no PG table) | relational identity | EXISTING test_data_integrity.py:49; test_auth.py:29 |
| TC-DB-MON-001 | DB-MON-001 | HAPPY | migrated | pipeline writes | 1) holds/events/pools + dual ledgers + aggregates + outbox rows; 2) costs NULL never 0; 3) `purge_terminal`/`purge_old_events` bounded | billable truth | EXISTING test_analytics_consistency.py:107; test_request_logs.py:10 |
| TC-DB-CAT-001 | DB-CAT-001 | HAPPY | migrated | sync + admin writes | 1) providers creds ciphertext; 2) sync sources+runs; 3) canonical map; 4) embedding side tables | resolution truth | EXISTING test_model_repository.py:112; test_model_canonical_catalog.py:107 |
| TC-DB-CON-001 | DB-CON-001 | HAPPY | migrated | chat writes | 1) threads + versions + FTS index + shares; 2) search invalidated on delete | thread truth | EXISTING test_conversation_tree_versions.py:73; test_search.py:28 |
| TC-DB-KB-001 | DB-KB-001 | HAPPY | migrated; Qdrant up/down | ingest writes | 1) chunks+jobs + points keyed chunk_id+model_key; 2) migration dual namespaces; 3) Qdrant loss rebuildable from chunks | recoverable vectors | EXISTING test_live_qdrant_verify.py:171; test_kb_phase4.py:49 |
| TC-DB-AGT-001 | DB-AGT-001 | HAPPY | migrated | agent/run/tool writes | 1) agents 9 tables + tools 4 + secrets 3; 2) full audit trail per run | auditable autonomy | EXISTING test_agent_runs_p5b.py:175; test_tools_p5c.py:79 |
| TC-DB-GRD-001 | DB-GRD-001 | HAPPY | migrated | admin + pipeline writes | 1) 5 tables; 2) assignments express global/key/agent scope | policy truth + history | EXISTING test_guardrails_policies.py:20 |
| TC-DB-OBS-001 | DB-OBS-001 | HAPPY | migrated | render/test/log/rate writes | 1) templates 3 + logging 4 + traces/spans 2 + scores 1; 2) retention purges bounded | observability truth | EXISTING test_prompt_logging.py:95; test_tracing_p6.py:39; test_observability_scores.py:124 |
| TC-DB-PRV-001 | DB-PRV-001 | HAPPY | migrated | user/admin writes | 1) consents 4 + docs 2 + incidents 5 + abuse 2; 2) erasure cascades audited | compliance truth | EXISTING test_privacy_dsr.py:24; test_incidents_cases.py:80 |
| TC-DB-ORG-001 | DB-ORG-001 | HAPPY | migrated | org writes | 1) 10 tables; 2) providers/models/keys/budgets/agents/KB org-tagged; 3) cross-org → 404 | tenancy truth | EXISTING test_org_tables.py:92; test_scope_isolation.py:160 |
| TC-DB-MEM-001 | DB-MEM-001 | HAPPY | migrated | domain writes | 1) facts+embeddings correct-versioned + expiry; 2) attachments object refs; 3) evals 3 + benchmarks + notifications | misc truth | EXISTING test_memory_p6.py:101; test_attachments.py:103; test_evals_p6.py:28 |
| TC-DB-KEY-001 | DB-KEY-001 | HAPPY | Valkey up/down | domain reads/writes | 1) every key via `keys.py:12-118`; 2) TTLs per `constants.py`; 3) loss → Postgres/S4 snapshot (`SpendSource`); 4) outage → bypass, never 500 (`call_sync default:274`) | lossy-cache rule | EXISTING test_cache.py:43; test_caching.py:25 |

### PERF (4)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-PERF-001 | PERF-SLO-001 | BOUND | seam call | deadline ms | 1) internal seam 50ms SLO breach → caller 503/502 degraded; 2) `x-deadline-ms` breach → 504; 3) never hangs | budgets enforced | EXISTING rust tests/api.rs:291 |
| TC-PERF-002 | PERF-SLO-002 | BOUND | — | failures/timeouts | 1) 5 fails → open 30s; 2) attempts 3, backoff 0.2→2.0s; 3) guardrail isolate 12s; 4) idem waiter 30s; 5) claim TTLs 600s/24h; 6) Py/Rust identical | constants pinned | EXISTING test_reliability_p2b.py:51; rust differential.rs |
| TC-PERF-003 | PERF-SLO-003 | BOUND | lifespan started | ticks + full queue | 1) holds 5m / eval 5m / health 24h / rollup 1h / 5 daily fire; 2) promptlog queue-full → drop+metric, request path unaffected | never blocks | EXISTING test_prompt_logging_queue.py:44; test_retention_sweeps_p1.py:171 |
| TC-PERF-004 | PERF-SLO-004 | BOUND | compose deploy | — | Documented only: backend 4g/2cpu, embd/ocr 2g/2cpu, laya loopback-only; backend↔platform-workspace share `${BACKEND_PORT}:8000` — orchestrator stops monolith first (B132). NO TEST by design. | ops-runbook item, not a test | TEST-GAP by design (Part 8 must NOT add one) |

### ERR (10)

| TC ID | REQ | Cat | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|---|
| TC-ERR-001 | ERR-TAX-001 | HAPPY | any error | exception | 1) envelope `{code,message,details,request_id}` + status; 2) ≥500 logged warning, <500 info; 3) S2 `provider_error_payload` classified, never raw; 4) Rust AppError mirrors + `is_retryable_code` | 24 codes, 15 subclasses | EXISTING test_errors.py:21; test_services_boundary.py:33; rust error.rs:246 |
| TC-ERR-002 | ERR-DEP-001 | INT | provider failing | failures | 1) 5xx/timeout counted; 2) open → 503 fast-fail; 3) single half-open probe; 4) `describe` surfaces state; 5) no charge (settle on actual) | breaker 5→open 30s | EXISTING test_reliability_p2b.py:51 |
| TC-ERR-003 | ERR-DEP-002 | INT | Valkey down | requests | 1) slower-correct responses; 2) spend falls back to Postgres; 3) `/health/ready` reflects; 4) never 500 for cache | degrade, Postgres truth | EXISTING test_cache.py:78 |
| TC-ERR-004 | ERR-DEP-003 | INT | Postgres down | writes + Valkey-served reads | 1) `/health/ready` 503; 2) no writes accepted; 3) some reads survive; 4) outbox replays on return | no data risk | EXISTING test_health.py:10; test_infra_e2e.py |
| TC-ERR-005 | ERR-DEP-004 | INT | Qdrant down | retrieval call | 1) empty context, chat continues ungrounded, logged; 2) rebuild from chunks on return | RAG-empty fail-closed | EXISTING test_kb_timeouts.py:23; test_live_qdrant_verify.py:171 |
| TC-ERR-006 | ERR-DEP-005 | INT | sidecar down | ingest/eval/chat | 1) ingest jobs retry bounded; 2) guardrail evaluator skipped, deterministic enforced; 3) RAG keyword-fallback; 4) blocking extract/test → 502 | degraded, never silent corruption | EXISTING test_kb_timeouts.py:23; test_embd_exhaustive.py:169 |
| TC-ERR-007 | ERR-DEP-006 | SEC | KEK mismatch | decrypt call | 1) decrypt fail → mapped 502; 2) ciphertext intact; 3) restore KEK recovers (versioned secrets) | rotation recovery | NEW (TEST-GAP direct `core/crypto.py` unit) — indirect EXISTING test_provider_lifecycle.py; test_audit_keys_ip.py |
| TC-ERR-008 | ERR-DEP-007 | BOUND | skewed clocks | concurrent spend | 1) reservation key serializes (atomic INCR), loser 429; 2) window edges bounded; 3) TTLs self-heal | eventual consistency | EXISTING test_routing_budgets_p2.py; test_audit_ratelimit.py:168 |
| TC-ERR-009 | ERR-DEP-008 | BOUND | — | giant/non-Latin payloads | 1) oversize → 413 pre-DB; 2) non-Latin stored verbatim, never 500; 3) scanners language-limited (documented gap) | 413/verbatim | EXISTING test_attachments.py:131; test_errors.py:21 |
| TC-ERR-010 | ERR-REC-001 | INT | crash/restart | — | 1) boot sweep RUNNING→FAILED with reason ×3 apps; 2) `recover_run` reaps stuck; 3) `reconcile_expired` refunds; 4) 10s drain then partial-as-FAILED; 5) tombstones beat stale cache; 6) never double-charge | resumable/audited | EXISTING test_live_e2e_sweep.py:118; test_retention_sweeps_p1.py:171 |

## B. State machines (§7.5) — valid + invalid transitions

Conventions: `→` valid; `⇏` invalid (must be rejected or no-op as stated). Each row is an executable TC.

### SM-1 provider (`providers` + validation cache)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM1-01 | FUN-PRV-001..008 | STATE | ∅ → registered → validating → active | create → draft-validate → validate-existing | active servable; validation cached | EXISTING test_providers.py:22; test_validation_matrix.py:85 |
| TC-SM1-02 | FUN-PRV-001..008 | STATE | active → degraded → active | provider 5xx → breaker open (degraded) → half-open probe success | degraded visible in reliability view; auto-recover | EXISTING test_reliability_p2b.py:51 |
| TC-SM1-03 | FUN-PRV-003/004 | STATE | active → inactive → active; active → deleted | patch disable → re-enable; delete | inactive excluded from listing/models; no orphans | EXISTING test_provider_lifecycle.py:41 |
| TC-SM1-04 | FUN-PRV-007 | STATE | validating ⇏ deleted; deleted ⇏ active | 1) validate a deleted provider → 404; 2) reactivate deleted → 404 (re-register required) | invalid transitions rejected | NEW (Part 8) |

### SM-2 generation (`generation_runs` + Valkey state)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM2-01 | FUN-GEN-001..003 | STATE | QUEUED → RUNNING → SUCCEEDED | start → stream to terminal | terminal row once; cache cleared | EXISTING test_generations.py:98 |
| TC-SM2-02 | FUN-GEN-002 | STATE | RUNNING → CANCELLED | cancel mid-stream | partial persisted as CANCELLED | EXISTING test_generations.py:157 |
| TC-SM2-03 | FUN-GEN-002 | STATE | RUNNING → FAILED | provider mid-stream failure | partial + FAILED; hooks still run | EXISTING test_generations.py:266 |
| TC-SM2-04 | FUN-GEN-001 | STATE | RUNNING ⇏ RUNNING (second start) | double start same conversation | 409; exactly one winner under concurrency | EXISTING test_generations.py:241 |
| TC-SM2-05 | FUN-GEN-003 | STATE | terminal ⇏ any (no refinish) | double-finish injection | single terminal row; idempotent | EXISTING test_generations.py:98 |
| TC-SM2-06 | ERR-REC-001 | STATE | RUNNING → FAILED (boot sweep) | restart with stale RUNNING | sweep marks FAILED + reason; reattach 404s | EXISTING test_generations.py:312 |

### SM-3 reservation/hold (`budget_holds`: held → settled|refunded|expired)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM3-01 | FUN-BUD-002 | STATE | held → settled | settle with actual (incl. over-draw extra) | SETTLED; buckets INC | EXISTING test_routing_budgets_p2.py:204 |
| TC-SM3-02 | FUN-BUD-002 | STATE | held → refunded | refund on cancel/fail | REFUNDED; counters reconcile | EXISTING s1_outbox/test_outbox.py:108 |
| TC-SM3-03 | FUN-BUD-002 | STATE | held → expired | let TTL lapse + sweep | EXPIRED via `reconcile_expired:202` | EXISTING test_retention_sweeps_p1.py:88 |
| TC-SM3-04 | FUN-BUD-002 | STATE | settled ⇏ refunded; refunded ⇏ settled | settle then refund (and reverse) | single transition enforced (`test_outbox.py:132` replay) | EXISTING s1_outbox/test_outbox.py:108; s1_outbox/test_outbox.py:132 |
| TC-SM3-05 | FUN-GTW-009 | STATE | expired ⇏ settled | settle after expiry | refund-wins; no double-spend | EXISTING s1_outbox/test_outbox.py:132 |

### SM-4 agent run (`agent_runs`: QUEUED → RUNNING ⇄ awaiting_approval → terminal)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM4-01 | FUN-AGT-003/004 | STATE | QUEUED → RUNNING → SUCCEEDED | invoke → loop to caps | terminal RunOut; steps persisted | EXISTING test_agent_runs_p5b.py:175 |
| TC-SM4-02 | FUN-AGT-005 | STATE | RUNNING → awaiting_approval → RUNNING → SUCCEEDED | risky tool → approve → resume | parked executes only after decision | EXISTING test_agent_runs_p5b.py:341 |
| TC-SM4-03 | FUN-AGT-005 | STATE | awaiting_approval → rejected-terminal | reject decision | terminal; tool never executed | EXISTING test_agent_runs_p5b.py:341 |
| TC-SM4-04 | FUN-AGT-004 | STATE | RUNNING → FAILED (caps/cost/org-exit) | exceed 10 steps / 10 tools / $1 / 300s; org-exit | `caps_stop`/`_over_cost`/`_org_still_member` | EXISTING test_agent_runs_p5b.py:208 |
| TC-SM4-05 | FUN-AGT-006 | STATE | * → CANCELLED | cancel from QUEUED/RUNNING/awaiting | terminal; idempotent re-cancel returns same | EXISTING test_agent_runs_p5b.py:238 |
| TC-SM4-06 | FUN-AGT-006 | STATE | terminal ⇏ CANCELLED (no-op, not error) | cancel SUCCEEDED/FAILED run | returns terminal unchanged (idempotent, not 409) | EXISTING test_agent_runs_p5b.py:238 |
| TC-SM4-07 | ERR-REC-001 | STATE | RUNNING → FAILED (recover) | orphan run + recover | `recover_run:848` reaps with reason | EXISTING test_evals_worker_p1.py:159 |

### SM-5 KB document/job (`kb_documents` + `ingest_jobs`: uploaded → extracting → chunking → embedding → indexed | failed)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM5-01 | FUN-KB-002 | STATE | uploaded → extracting → chunking → embedding → indexed | happy-path ingest | terminal indexed; provenance complete | EXISTING test_kb_p4_services.py:66; test_kb_phase4.py:162 |
| TC-SM5-02 | FUN-KB-002 | STATE | * → failed → extracting (bounded retry) | sidecar 503 mid-stage | job FAILED + retry resumes at stage (not from ∅) | EXISTING test_infra_e2e.py:293 |
| TC-SM5-03 | FUN-KB-002 | STATE | indexed ⇏ extracting | re-extract an indexed doc without new version | rejected or new version (never in-place rewrite) | EXISTING test_kb_phase4.py:115 |
| TC-SM5-04 | FUN-KB-006 | STATE | any-non-terminal → purged | delete doc / retention / DSR | vectors+rows deleted; audit row | EXISTING test_kb_phase4.py:281 |
| TC-SM5-05 | FUN-KB-004 | STATE | indexed → dual-write → cutover → retired (migration) | start/cutover/rollback/retire | rollback restores read path in one update | EXISTING test_kb_phase4.py:207 |

### SM-6 conversation (active ⇄ compacting; deleted → purged)

| TC ID | REQ | Cat | Transition | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-SM6-01 | FUN-GEN-005 | STATE | active → compacting → active(new root) | manual compact | new compacted root; old versions kept | EXISTING test_compaction.py:174 |
| TC-SM6-02 | FUN-GEN-004 | STATE | active → branched (sibling) | edit/regenerate | sibling version; active path pointer moves | EXISTING test_conversation_tree.py:24 |
| TC-SM6-03 | FUN-GEN-005 | STATE | compacting ⇏ send-new-on-compacted | send during compact | uses uncompacted context (`compaction_gaps:381`) | EXISTING test_compaction_gaps.py:381 |
| TC-SM6-04 | FUN-PRIV-003 | STATE | deleted → purged | DSR erasure / retention | FTS invalidated; vectors purged | EXISTING test_message_history.py:314; test_privacy_dsr.py:24 |
| TC-SM6-05 | FUN-GEN-004 | STATE | deleted-message ⇏ select | select deleted message | 404, leaf unchanged | EXISTING test_conversation_tree_versions.py:343 |

## C. 14-item report (mandatory; counts per file)

1. Requirements covered: **220/220** (SEC 25 · API 10 · FUN 97 · INT 28 · UI 34 · DB 12 · PERF 4 · ERR 10). All `SPECIFIED`, 0 `VERIFIED`.
2. MASTER TCs: **272** (220 base one-per-requirement + 33 SM transitions + 19 TEST-GAP extra NEW/multi-case splits). Per file: MASTER 272 · NEGATIVE 63 · BOUNDARY/WORST 51 (27 BND + 24 WST) · UI/UX 53 · SECURITY 39 · INTEGRATION 52 (+ R-flow sub-bullets). Total catalog ≈ **530 cases**.
3. EXISTING anchors: every non-GAP requirement cites ≥1 verified `file:line` from the live tree (backend `bemap`, frontend `femap`, rust `rsmap`).
4. NEW (Part 8 priority = TEST-GAP): FUN-GTW-004 selector unit (+TC-GTW-004-02); FUN-PRV-009/010 dedicated (+TC-PRV-009-02/010-02); FUN-PRV-012 probe-cache unit (+TC-PRV-012-02); FUN-AGT-009 secrets unit (+TC-AGT-009-02); FUN-ADM-001 `services/admin/*` units (+TC-ADM-001-02); FUN-PRIV-011 notifications (+TC-PRI-011-02); INT-SVC-010 scheduler isolation (+TC-SVC-010-02); ERR-DEP-006 `core/crypto` unit (TC-ERR-007); UI-ADM-001/UI-DOC-001/UI-NOT-001/UI-HLT-001/UI-A11Y-003 page tests; SM invalid-transition TC-SM1-04 (provider).
5. LIVE-ONLY cases (external provider/keys): TC-KB-005-01 (BGE/live RAG), TC-MCP-001-01 live slice, TC-PRI-009-01 thin slice, TC-SDC-001-01 live corpus, sidecar live sweeps — all marked; never destructive on real data.
6. F-01..F-37: all 37 appear in ≥1 TC row (F-27 via TC-MDL-002-01).
7. B1..B132: all 132 referenced (B119–B132 via TC-ERR/TC-PERF rows).
8. Corrections honored: 440 modules, 188 test files, 11 services, 62 org routes, 14 embd routes, 24 codes, 422 media, D4/D5 rejected, D6 downgrade, D11 nuance, counts per cross-validation table.
9. Status honesty: `Actual` column empty everywhere — nothing claimed verified; Part 8 fills it.
10. Evidence rule: every TC carries `file:line` (EXISTING) or explicit `NEW (Part 8)`; the single UNVERIFIED-EVIDENCE flag (SEC-ORG-007 guard line) is inherited — TC-ORG-007-01 cites isolation suites, not a guard line.
11. No placeholders: no TBD; every TC has preconditions, inputs, numbered steps, expected, evidence.
12. Frontend-only rows (no backend TC invented): TC-UI-SHL-002/003, TC-UI-DOC-001.
13. Strongest gaps flagged: dormant `clients/s2|s3|s4` HTTP (zero refs — TC-SVC-007-01 covers the live local path; no TC asserts dormant HTTP), `reconcile.py`/`selector.py`/`crypto.py`/`egress.py` units, `apps/*` boot, scheduler isolation, admin-page/notifications/docs/health/responsive, port-trap (by design).
14. Freeze verdict carried: GO — catalog adds no scope beyond reconciled 453 endpoints / 100 tables / 132 behaviors / 45 routes; companion files NEGATIVE/BOUNDARY_AND_WORST/UI_UX/SECURITY/INTEGRATION hold the specialized slices.

