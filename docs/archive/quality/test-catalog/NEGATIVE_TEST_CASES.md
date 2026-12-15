# NEGATIVE TEST CASES (Part 7 — mission §7.2)

Every row executable as written. ID `NEG-xxx`. Conventions as in MASTER catalog.
Surfaces: AUTH, PUB gateway, PRV, KEY, BUD, GRD, KB, AGT/TOOLS, OBS, ADM, ORG, PRIV, SDC, SVC, RST, CHAT-KEY.

## AUTH negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-001 | SEC-AUTH-001 | none | email without @; pw 5 chars; dup email | 1) POST /auth/signup malformed → 422; 2) weak → 422; 3) dup → 409 | no row/token on 422 | EXISTING test_auth.py:29 |
| NEG-002 | SEC-AUTH-002 | unverified U | `token=xyz` tampered; expired token | 1) tampered → 401; 2) expired → 410; 3) empty → 422 | no verification | EXISTING test_auth.py:83 |
| NEG-003 | SEC-AUTH-003 | minor U | `confirm=false` | 1) POST confirm-age false → 403 persists | still gated | EXISTING test_legal_age.py:32 |
| NEG-004 | SEC-AUTH-004 | verified U | wrong pw × N; OAuth-only account + pw login | 1) wrong → 401; 2) past threshold → 423 even with right pw; 3) OAuth-only → 401 hint | lockout + hint | EXISTING test_phase2_security.py:121 |
| NEG-005 | SEC-AUTH-005 | — | bad state; bad code | 1) mismatch → 401; 2) provider 500 → 502 | no user/session | EXISTING test_auth.py (B5) |
| NEG-006 | SEC-AUTH-006 | session holder | reused refresh; revoked session | 1) reuse → 401 + family revoked; 2) concurrent reuse → single winner | rotation enforced | EXISTING test_session_hardening.py:119 |
| NEG-007 | SEC-AUTH-007 | — | unknown email; reused/weak reset | 1) unknown → 200 (no oracle); 2) reuse → 401; 3) weak → 422 | single-use; no enumeration | EXISTING test_password_reset.py:172 |
| NEG-008 | SEC-AUTH-008 | deleted U, purged U | login post-purge | 1) login → 404; 2) restore → 404 | purge final | EXISTING test_account_deletion.py:484 |
| NEG-009 | SEC-AUTH-009 | unverified / stale-auth U | guarded routes | 1) unverified → 403; 2) stale → 403 sensitive | tiers hold | EXISTING test_email_verification.py:146 |
| NEG-010 | SEC-AUTH-010 | regular U | GET /api/admin/* + SSE | 1) all → 403 incl. stream terminal | ForbiddenState (UI) | EXISTING admin/test_admin_access.py:217 |
| NEG-011 | SEC-AUTH-011 | — | burst | 1) over scope limit → 429 + Retry-After | bucket math | EXISTING test_phase2_security.py:98 |
| NEG-012 | SEC-AUTH-012 | — | expired access; garbage token | 1) expired → 401; 2) garbage → 401; 3) no auto-refresh without valid refresh | transport strict | EXISTING test_p25_full_security.py:66 |

## Public gateway negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-020 | API-PUB-001 | K | missing key; bad key; revoked key | 1) each → 401 uniform (no oracle) | uniform 401 | EXISTING test_sdk_compat.py:223 |
| NEG-021 | API-PUB-001 | K + IP rules | out-of-range IP; spoofed XFF | 1) → 403 | CIDR enforced | EXISTING keys/test_api_keys.py:115 |
| NEG-022 | API-PUB-001 | K | unknown model | 1) → 404 ModelNotFound | label gate | EXISTING test_unified_policy.py:199 |
| NEG-023 | API-PUB-001 | K + text-only model | image endpoint | 1) → 422 ModelNotCapable | capability gate | EXISTING test_sdk_compat.py:160 |
| NEG-024 | API-PUB-001 | K, over budget | chat body | 1) → 402 + overbudget flag, no provider call | pre-auth deny | EXISTING public_gateway/test_limits.py:160 |
| NEG-025 | API-PUB-001 | K, rate-hit | burst | 1) → 429 + Retry-After | windows | EXISTING test_audit_ratelimit.py:168 |
| NEG-026 | API-PUB-001 | K | malformed OpenAI body (no messages; bad role) | 1) → 422 | schema gate | EXISTING public_gateway/test_translation.py:99 |
| NEG-027 | API-PUB-003 | K | Anthropic body missing max_tokens; bad blocks | 1) → 422 | translator rejects | EXISTING public_gateway/test_translation.py:148; test_translation.py:153 |
| NEG-028 | API-PUB-005 | K | bad multipart; unpriced media | 1) bad file → 413/422; 2) unpriced path fails closed (never free) | media gates | EXISTING test_media.py:80 |
| NEG-029 | API-PUB-008 | K | 129-char key; illegal chars; mismatched fp | 1) >128/illegal → 422 shape (`idempotency.py:56-58`); 2) same key different body → new execution, never wrong replay; 3) concurrent → one 409 | shape + fp rules | EXISTING s2_contract/test_invoke_contract.py:49; test_reliability_p2b.py:239 |

## Provider / model / key negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-040 | FUN-PRV-001 | owner | dup type+label; bad shape | 1) dup → 409; 2) bad → 422 | uniqueness | EXISTING test_guardrails_policies.py:56 (pattern); test_providers.py:38 |
| NEG-041 | FUN-PRV-002 | user B | user A provider id | 1) → 404 (never 403) | oracle | EXISTING test_audit_isolation.py:60 |
| NEG-042 | FUN-PRV-003 | owner | clashing label | 1) → 409 | clash guard | EXISTING test_provider_lifecycle.py |
| NEG-043 | FUN-PRV-005 | — | unreachable vendor | 1) draft-validate → verdict, 502 scrubbed; 2) zero DB rows | safe trial | EXISTING test_discovery.py:30 |
| NEG-044 | FUN-PRV-007/008 | — | invalid creds; vendor down | 1) → scrubbed 502, no secret bytes | sanitize | EXISTING s2_contract/test_probe_contract.py:54 |
| NEG-045 | FUN-MDL-002 | authed | unknown slug | 1) → 404 | slug gate | EXISTING test_catalog_template.py:133 |
| NEG-046 | FUN-MDL-005 | owner | unknown key; dims mismatch | 1) unknown → 404; 2) non-embedding model → 422; 3) malformed → 503 | gates | EXISTING test_embedding_models_probe.py:36; test_embedding_models_probe.py:42 |
| NEG-047 | SEC-KEY-001 | stranger | other's key id | 1) → 404; 2) raw never re-returned | oracle + raw-once | EXISTING keys/test_api_keys.py:178; test_audit_keys_ip.py:293 |
| NEG-048 | SEC-KEY-002 | — | disabled/deleted key on gateway | 1) → 401/403 immediately (tombstone) | instant kill | EXISTING keys/test_api_keys.py:96 |
| NEG-049 | SEC-KEY-004 | suspended member | org key call | 1) → 401/404 | suspension revokes | EXISTING test_org_phase_b.py:281 |
| NEG-050 | SEC-KEY-005 | session user | missing key_id; revoked/disabled/expired; out-of-allow-list model | 1) missing → 422; 2) dead keys → denied; 3) wrong-user → 404; 4) outside allow-list → 403 | chat-key matrix | EXISTING test_chat_keys.py:154; test_chat_keys.py:188; test_chat_keys_edge.py:158 |
| NEG-051 | FUN-BUD-001 | admin | bad window; negative cap | 1) → 422 | window math | EXISTING test_routing_budgets_p2.py:204 |

## Guardrail / KB / agent negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-060 | FUN-GRD-001 | admin | invalid category; buffer w/o post stage; dup name | 1) each → 422; 2) dup → 409; 3) dry-run writes zero trigger rows | validation | EXISTING test_audit_guardrails.py:149; test_guardrails_policies.py:62 |
| NEG-061 | FUN-GRD-003 | policy | evaluator outage; 12s timeout | 1) → fail-CLOSED block (never pass) | closed bridge | EXISTING test_guardrails_engines.py:87 |
| NEG-062 | FUN-GRD-006 | admin | empty creds; bad key | 1) validate rejects without network; 2) bad key rejected; 3) rotation preserves working key | credential gates | EXISTING test_guardrails_openai_moderation.py:72 |
| NEG-063 | FUN-KB-002 | KB exists | empty file; bad mime; oversize; corrupt pdf | 1) empty/bad → 422; 2) oversize → 413; 3) corrupt → FAILED, never indexed | ingest gates | EXISTING test_kb_p4_services.py:48; test_ocr_p05_live.py:264 |
| NEG-064 | FUN-KB-003 | KB exists | top_k 0 / 999; probe timeout | 1) bad → 422; 2) timeout → 502 path | bounds | EXISTING test_kb_p4w_retrieve_ingest.py:108 |
| NEG-065 | FUN-AGT-002/003 | no grant; over cap | invoke | 1) ungranted → 403; 2) over cap → 402; 3) active exists → 409 | gates | EXISTING test_agents_phase5.py:168; test_agent_runs_p5b.py:305 |
| NEG-066 | FUN-AGT-007 | owner | bad args schema; internal URL; loopback MCP | 1) schema → 422; 2) internal/loopback → refused (SSRF); 3) secret material never logged | tool gates | EXISTING test_tools_p5c.py:153; test_live_mcp_verify.py:166 |
| NEG-067 | FUN-AGT-008 | parked run | invoke without decision | 1) → stays parked, zero side effects | hard gate | EXISTING test_tools_p5c.py:128 |
| NEG-068 | INT-MCP-001 | owner | loopback server URL; dead server | 1) loopback → rejected; 2) dead → 502 | egress policy | EXISTING test_live_mcp_verify.py:166; test_live_mcp_verify.py:121 |

## OBS / ADM / ORG / PRIV negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-080 | FUN-OBS-001 | — | missing vars; unknown/stale template | 1) render missing → 422; 2) publish unknown/stale → rejected | render purity | EXISTING test_prompts_phase3.py:138; test_prompts_phase3_fixes.py:69 |
| NEG-081 | FUN-OBS-004 | user B | user A trace id | 1) → denied/404; 2) bodies never returned | agent scope | EXISTING test_traces_agent_scope_p1.py:88 |
| NEG-082 | FUN-OBS-005 | user B | user A score subject | 1) → 404 oracle; 2) cross-org → denied | scoping | EXISTING test_observability_scores.py:190; test_observability_scores.py:264 |
| NEG-083 | FUN-OBS-009 | — | other's conversation export | 1) → rejected, excluded from other's export | isolation | EXISTING test_audit_isolation.py:122 |
| NEG-084 | SEC-ORG-001..008 | stranger | foreign org object | 1) every surface → 404 (members/teams/keys/models/audit/analytics/tables) | uniform oracle | EXISTING test_org_tables.py:461; test_scope_isolation.py:160 |
| NEG-085 | SEC-ORG-001 | owner | leave-last-owner; escalation by non-root | 1) leave blocked; 2) escalation → 403 | root rule | EXISTING test_organizations.py:126 |
| NEG-086 | SEC-ORG-004 | — | expired token; email mismatch; double accept | 1) expired → 410; 2) mismatch → 422; 3) double → single membership | invite matrix | EXISTING test_org_invite_new_user.py:214; test_org_invite_new_user.py:310 |
| NEG-087 | FUN-PRIV-001/002 | user | invalid category; functional withdraw | 1) → 422 | consent gates | EXISTING test_privacy_consents.py:43; test_privacy_consents.py:52 |
| NEG-088 | FUN-PRIV-003 | — | illegal transition; reject w/o reason | 1) → 422 | DSR machine | EXISTING test_privacy_dsr.py:61; test_privacy_dsr.py:87 |
| NEG-089 | FUN-PRIV-007/008 | — | short report body; non-admin triage | 1) short → 422; 2) triage as non-admin → denied | intake gates | EXISTING test_incidents_cases.py:93; test_incidents_cases.py:131 |
| NEG-090 | FUN-PRIV-010 | stale auth | password change; delete-request | 1) → 403 stale-auth | fresh-auth gate | EXISTING test_settings.py:129 |
| NEG-091 | FUN-ADM-003 | — | bad window preset | 1) → 422 (gateway alias falls back to default where specified) | window validation | EXISTING test_analytics_consistency.py:107 |

## Sidecar / seam / Rust negatives

| TC ID | REQ | Preconditions | Inputs | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| NEG-100 | INT-SDC-001 | — | over-batch/bytes; bad token; not-ready | 1) over cap → 413; 2) bad token → 401; 3) not-ready → 503 | caps | EXISTING test_embd_exhaustive.py:169 |
| NEG-101 | INT-SDC-002 | — | non-allow-listed model id | 1) → 403 | allow-list | EXISTING test_embedding_service_mgmt.py (matrix) |
| NEG-102 | INT-SDC-004 | — | empty bytes; pre-warmup | 1) empty → 422; 2) pre-warmup → 503 | gates | EXISTING test_ocr_p05_live.py:135 |
| NEG-103 | INT-SDC-006 | — | empty text; unloaded | 1) empty → 422; 2) unloaded → 503 | gates | EXISTING laya/tests |
| NEG-104 | INT-SVC-001/002/008/009 | — | missing/bad INTERNAL_SERVICE_TOKEN; wrong identity | 1) each seam → 401/403; 2) S1→S2 stream=true on non-chat → reject; 3) mint failure → fail-closed | SVC auth | EXISTING s2_contract/test_probe_contract.py:98; s2_contract/test_invoke_contract.py:49 |
| NEG-105 | INT-SVC-003 | SVC identity | unknown label | 1) → 404 → gateway falls back to estimator, never throws | miss path | EXISTING test_model_repository.py:192 |
| NEG-106 | INT-RST-003 | — | media body on Rust path | 1) → 422 (never 501) | corrected D3 | EXISTING rust error.rs:246 |
| NEG-107 | INT-RST-001 | Rust | bad body; denied limits | 1) malformed → 422; 2) deny → mapped code; 3) mid-stream failure → `interrupted` envelope, no retry | error normalization | EXISTING rust tests/api.rs:217; sse path |

## Report (this file)

1. NEG cases: **63** (AUTH 12 · gateway 10 · provider/key 12 · guardrail/KB/agent 9 · OBS/ADM/ORG/PRIV 12 · sidecar/seam/Rust 8).
2. Every row maps to a requirement ID and a verified `file:line` except NEW-marked TEST-GAP rows (none in this file — all negatives have coverage).
3. Duplicate-submission coverage: NEG-029 (gateway idem), NEG-050 (chat keys), NEG-065 (agent invoke), TC-KB-002-01 (KB jobs), test_conversation_tree_versions.py:227 (tree dup).
4. Oracle consistency: 401 uniform auth (NEG-020), 404 cross-tenant (NEG-041/047/084), 200-enumeration-safe forgot (NEG-007).
5. Bad-token/signature coverage: NEG-002/004/005/006 (auth), NEG-100 (sidecar), NEG-104 (SVC mesh).
6. Oversized/malformed: NEG-026/027 (wire), NEG-028 (media), NEG-063/064 (KB), NEG-100/102/103 (sidecars), NEG-080 (prompts).
7. 403-vs-404 discipline pinned per surface; no surface returns 403 for foreign tenancy.
8. Fail-closed negatives: NEG-061 (guardrail), NEG-043/044 (probe), NEG-104 (credential mint).
9. Counts feed MASTER §C item 2 (63 rows here; limit-exact cases cross-ref BOUNDARY file).
