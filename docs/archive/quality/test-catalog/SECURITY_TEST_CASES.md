# SECURITY TEST CASES (Part 7)

ID `SEC-T-xxx`. Attacker models: anonymous outsider, authenticated non-member,
member without permission, suspended member, malicious tool/MCP server, curious admin.
Oracle discipline: auth failures → uniform 401; foreign tenancy → 404 (never 403).

## Auth / session / transport (per surface: /auth, /auth/google, /settings, cookies)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-001 | SEC-AUTH-004 | POST /auth/login | 1) wrong pw × threshold → 423; 2) timing/shape identical for unknown vs known email; 3) OAuth-only + pw → 401 hint | lockout + no oracle | EXISTING test_phase2_security.py:121; test_password_reset.py:172 |
| SEC-T-002 | SEC-AUTH-006 | refresh rotation | 1) steal-and-reuse refresh → 401 + whole family revoked; 2) concurrent double-use → single winner | theft contained | EXISTING test_session_hardening.py:119 |
| SEC-T-003 | SEC-AUTH-006/009 | sessions list/revoke | 1) `GET /settings/sessions` scoped to self; 2) revoke-other-session id; 3) other user's session id → 404 | self-only | EXISTING test_settings.py:167 |
| SEC-T-004 | SEC-AUTH-005 | OAuth callback | 1) state mismatch → 401; 2) code replay → 401; 3) no session minted on failure | CSRF-safe | EXISTING test_auth.py (B5) |
| SEC-T-005 | SEC-AUTH-007 | forgot/reset | 1) unknown email → 200 same shape; 2) token reuse → 401; 3) token space unguessable (hashed rows) | enumeration-safe | EXISTING test_password_reset.py:172; test_password_reset.py:199 |
| SEC-T-006 | SEC-AUTH-009/010 | all guarded routes | 1) no token → 401; 2) tampered JWT → 401; 3) expired access → 401; 4) admin routes as user → 403 | tiers hold | EXISTING test_p25_full_security.py:34; admin/test_admin_access.py:217 |
| SEC-T-007 | SEC-AUTH-012 | cookie transport | 1) refresh httpOnly (no JS read); 2) access in localStorage + presence cookie only; 3) logout clears + server kills | theft-resistant | EXISTING store/auth.test.ts:37 |

## Tenant isolation (per surface: providers, keys, models, conversations, KB, agents, logs, analytics, tables)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-010 | SEC-ORG-007 | every org-scoped CRUD | 1) as outsider/stranger, GET/PATCH/DELETE foreign id on each surface → 404 everywhere | uniform oracle | EXISTING test_scope_isolation.py:160; test_audit_isolation.py:60 |
| SEC-T-011 | SEC-ORG-007 | /orgs tables + analytics | 1) stranger with new query params → 404 (`test_org_tables.py:461`); 2) analytics excludes foreign org rows | no leak via params | EXISTING test_org_tables.py:461; test_org_member_analytics.py:78 |
| SEC-T-012 | SEC-KEY-005 | chat keys | 1) removed member's org key dead, personal lives; 2) stranger excluded from other's org key; 3) wrong-user key_id → 404 | membership-bound | EXISTING test_chat_keys_edge.py:187; test_chat_keys_edge.py:355; test_chat_keys.py:188 |
| SEC-T-013 | FUN-AGT-002 | agent invoke + run reads | 1) ungranted invoke → 403; 2) run/step reads without grant → denied; 3) team-grant flows scoped | grant-scoped | EXISTING test_agents_phase5.py:168 |
| SEC-T-014 | FUN-OBS-002/003 | prompt logs | 1) cross-workspace detail → 404; 2) forged workspace/key filters → 404; 3) member without perms cannot view/update | filter oracle | EXISTING test_prompt_logging_acceptance.py:284; test_prompt_logging_gaps.py:117 |
| SEC-T-015 | FUN-OBS-004 | traces | 1) cross-agent trace → denied; 2) inspector scrubs body keys; 3) span rows refs-only | agent scope | EXISTING test_traces_agent_scope_p1.py:88; test_traces_agent_scope_p1.py:122 |
| SEC-T-016 | FUN-KB-001/005 | KB + retrieval | 1) cross-tenant retrieve → 404 / zero foreign hits; 2) Qdrant points tenant-filtered; 3) reindex cross-tenant → 404 | tenant-pinned vectors | EXISTING test_kb_p4w_retrieve_ingest.py:128; test_rag_local_verify.py:390; test_live_qdrant_verify.py:233 |
| SEC-T-017 | UI surfaces | share/public/analytics | 1) foreign share token of deleted conv → 404; 2) export excludes foreign conversations; 3) member analytics excludes others | read paths scoped | EXISTING test_cross_share_usage.py:357; test_audit_isolation.py:122 |

## Secrets redaction (providers, keys, traces, logs, admin, audit, MCP)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-020 | FUN-PRV-001/008 | provider CRUD + validate/discover | 1) all reads masked; 2) draft-validate verdict carries no secret; 3) probe cache keys/values secret-free; 4) validation message scrubbed | ciphertext/mask only | EXISTING test_providers.py:22; test_admin_validation_scrub.py:69; s2_contract/test_probe_contract.py:24 |
| SEC-T-021 | SEC-KEY-001 | key create/list/get | 1) raw exactly once; 2) never re-returned; 3) hash stored; 4) rotation replaces hash | raw-once | EXISTING keys/test_api_keys.py:39; test_audit_keys_ip.py:293 |
| SEC-T-022 | FUN-AGT-009 | secrets + credential broker | 1) masked reads; 2) resolve writes access event; 3) mint TTL + single-redeem + request binding; 4) secret material never logged | audited access | EXISTING test_agents_phase5.py:251; s2_contract/test_credential_broker.py:173; test_tools_p5c.py:203 |
| SEC-T-023 | FUN-OBS-004 | traces/spans/recorder | 1) recorder rejects content+secrets; 2) sanitize truncates; 3) get_trace never returns bodies | refs only | EXISTING test_tracing_p6.py:57; test_traces_agent_scope_p1.py:131 |
| SEC-T-024 | FUN-ADM-001 | admin aggregates | 1) privacy scanner: responses carry no content/secrets; 2) security audit scrubs secret fields; 3) KEK endpoint fingerprint only | aggregated-only | EXISTING admin/test_admin_privacy.py:150; test_p25_full_security.py:178; test_security_audit.py:141 |
| SEC-T-025 | FUN-AGT-007 | tool invoke audit | 1) audit carries args_hash only; 2) tool output redaction (`test_p25_full_security.py:192`); 3) retrieval redaction | hash-only audit | EXISTING test_tools_p5c.py:182; test_p25_full_security.py:192 |

## Internal auth (SVC mesh: S1↔S2↔S3↔S4, credential mint, Rust service JWT)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-030 | INT-SVC-001/009 | /internal/* key-context + mint | 1) no token → 401; 2) wrong service identity → 403; 3) mint store failure → fail-closed; 4) double-redeem → denied; 5) expired envelope rejected without consuming | SVC-only, single-use | EXISTING s1_boundary/test_s3_internal.py:75; s2_contract/test_credential_broker.py:154; test_credential_broker.py:173 |
| SEC-T-031 | INT-SVC-008 | probe seam | 1) needs auth; 2) wrong provider type → 422; 3) family mismatch → 422; 4) unknown type rejected | typed carriers | EXISTING s2_contract/test_probe_contract.py:69; test_probe_contract.py:85; test_probe_contract.py:98 |
| SEC-T-032 | INT-SVC-009 | Rust service_auth | 1) unknown service → reject; 2) roundtrip ok; 3) S3 ownership: no foreign-api imports | zero-trust | EXISTING rust service_auth.rs:43; s1_boundary/test_s3_ownership.py:144 |

## Injection (SSRF/DNS, prompt-injection, SQL/LIKE, upload malware, XSS)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-040 | INT-MCP-002 | tool/MCP URLs | 1) SSRF literals + schemes blocked; 2) DNS flip mid-fetch stays pinned; 3) redirect chain re-pins per host; 4) loopback blocked even with allowlist | pinned egress | EXISTING test_tool_dns_pinning.py:18; test_live_mcp_verify.py:166; test_audit_trustabuse.py:74 |
| SEC-T-041 | FUN-GRD-002 | prompt/output text | 1) injection/secret/PII/tool-action vectors → findings; 2) prompt-injection stays data (never executes) | detectors fire | EXISTING test_guardrails_engines.py:38; test_live_sec_reliability_org.py:218 |
| SEC-T-042 | FUN-KB-002 | uploads | 1) malicious uploads rejected, never indexed; 2) sniff-mismatch rejected; 3) corrupt/encrypted pdfs fail-closed | never indexed | EXISTING test_live_sec_reliability_org.py:169; test_kb_p4_services.py:58; test_raster_p0.py:219 |
| SEC-T-043 | FUN-OBS-008 | search/filters | 1) LIKE wildcards literal; 2) search injection inert; 3) no secrets via search | injection-safe | EXISTING test_workspace_overhaul.py:88; test_search.py:99 |
| SEC-T-044 | UI | render surfaces | 1) HtmlPreview denies scripts/same-origin/popups; 2) markdown markers leave code subtrees untouched | render-safe | EXISTING HtmlPreview.test.ts:38; __tests__/ResponseMarkdown.test.ts:66 |

## Rate limiting / budget bypass (per surface)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-050 | SEC-AUTH-011 | auth scopes | 1) login/resend/verify/google/reset bursts → 429; 2) success resets lockout counter (no free pass) | burst-limited | EXISTING test_phase2_security.py:98; test_email_verification.py:201; test_phase2_security.py:164 |
| SEC-T-051 | FUN-GTW-009/012 | public gateway | 1) rpm/rph/rpd + tpm/tpd trip → 429 + Retry-After; 2) restart cold counters; 3) Valkey outage → fail-open documented (never blocks legit) | windows hold | EXISTING test_audit_ratelimit.py:168; public_gateway/test_limits.py:67 |
| SEC-T-052 | FUN-GTW-005 | budget bypass attempts | 1) spend at cap → 402, no provider call; 2) concurrent burst cannot overspend; 3) personal key ignores org counter (and vice versa); 4) postgres fallback denies exhausted key | overspend impossible | EXISTING test_unified_policy.py:351; test_org_spend_cap.py:113; test_unified_policy.py:429 |
| SEC-T-053 | FUN-AGT-004 | agent cost caps | 1) run at $0.99 continues; 2) at $1.00 stops `max_cost_usd`; 3) attribution complete per run | caps enforced | EXISTING test_agent_runs_p5b.py:208; test_agent_runs_p5b.py:323 |
| SEC-T-054 | FUN-PRIV-008 | public intakes | 1) intake burst → rate-limited; 2) vuln short body → 422 (no spam store) | intake-limited | EXISTING test_incidents_cases.py:115 |

## Ledger access / attachment / Qdrant-filter / 404-oracle (per surface)

| TC ID | REQ | Surface | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| SEC-T-060 | FUN-GTW-010 | ledger reads | 1) key analytics requires ownership + live key; 2) cross-org export empty, no leak; 3) org retention write requires manage | scoped billing | EXISTING public_gateway/test_api_logs.py:289; test_observability_export.py:239 |
| SEC-T-061 | FUN-PRIV-003/004 | DSR + export | 1) cross-user DSR → 404; 2) export shape has no secrets; 3) full account export excludes others | scoped privacy | EXISTING test_privacy_dsr.py:101; test_privacy_dsr.py:112; test_audit_isolation.py:133 |
| SEC-T-062 | attachments | /attachments | 1) cross-user access → 404; 2) delete staged-only; 3) oversize/type rejected pre-store | owner-scoped | EXISTING test_attachments.py:147; test_attachments.py:167 |
| SEC-T-063 | DB-KB-001 | Qdrant filters | 1) retrieval always tenant-filtered; 2) 768 vs 2048 mixing refused; 3) malicious tenant filter cannot escape scope | filter-pinned | EXISTING test_rag_local_pipeline.py:181; test_live_qdrant_verify.py:233 |
| SEC-T-064 | SEC-ORG-007 | 404 oracle sweep | 1) providers/models/keys/conversations/KB/agents/traces/scores/exports: foreign id → 404 (never 403, never 200-empty-with-timing-delta) | uniform 404 | EXISTING test_audit_isolation.py:60; test_p25_full_security.py:89 |

## Report (this file)

1. Security cases: **39** across 6 families (auth 7 · isolation 8 · redaction 6 · internal 3 · injection 5 · rate/budget 5 · ledger/attach/filter/oracle 5).
2. Every TC names attacker model + surface + expected code; all have verified anchors except TEST-GAP-adjacent SEC-T-022 mint-TTL slice (covered) — no NEW needed here; crypto-direct unit lives in MASTER TC-ERR-007.
3. Oracle discipline verified per surface: 401 uniform auth, 404 foreign tenancy, 200-safe forgot.
4. Redaction verified at rest (DB), in transit (API), in cache (Valkey), in spans, in audits.
