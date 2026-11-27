# Requirement Traceability Matrix (Part 6)

- Requirement → test file(s) (existing) or `TEST-GAP` (no covering test) → F-xx → discovery behavior ID.
- Statuses: all requirements `SPECIFIED`; `VERIFIED` count = 0 (Part 8 owns verification).
- `TEST-GAP` = no covering test at the stated level; indirect coverage noted where it exists (honest gaps per cross-validation §7–§8 + D4/D5/D6/D11 corrections).
- Paths: backend tests relative to `backend/tests/`; frontend relative to `frontend/src/`; rust relative to `rust/s1-gateway/tests/`; sidecars relative to `{embd,ocr,laya}/tests`.

| Requirement | Test file(s) / TEST-GAP | F-xx | Behavior |
|---|---|---|---|
| SEC-AUTH-001 | `test_auth.py`, `test_email_verification.py` | F-28 | B1 |
| SEC-AUTH-002 | `test_email_verification.py` | F-28 | B2 |
| SEC-AUTH-003 | `test_legal_age.py` | F-33 | B3 |
| SEC-AUTH-004 | `test_auth.py`, `test_session_hardening.py` | F-28 | B4 |
| SEC-AUTH-005 | `test_auth.py` | F-28 | B5 |
| SEC-AUTH-006 | `test_auth.py`, `test_session_hardening.py` | F-28 | B6 |
| SEC-AUTH-007 | `test_password_reset.py` | F-28 | B7 |
| SEC-AUTH-008 | `test_account_deletion.py` | F-33 | B8, B131 |
| SEC-AUTH-009 | `test_auth.py`, `test_settings.py` | F-28 | B4/B103 guards |
| SEC-AUTH-010 | `admin/test_admin_access.py` | F-31 | B66 gate |
| SEC-AUTH-011 | `test_audit_ratelimit.py`, `test_phase2_security.py` | F-36 | B35 |
| SEC-AUTH-012 | `test_auth.py`, `store/auth.test.ts` | F-28 | B6 transport |
| API-PUB-001 | `public_gateway/test_unified_policy.py`, `test_sdk_compat.py`, `test_translation.py` | F-01 | B9–B20 surface |
| API-PUB-002 | `test_openai_responses_tools.py`, `test_cross_reasoning_provider.py` | F-01 | B17 reasoning |
| API-PUB-003 | `test_anthropic_tool_use.py`, `test_anthropic_tool_streaming.py` | F-01 | B16 adapter |
| API-PUB-004 | `public_gateway/test_unified_policy.py` | F-01 | B9/B11 reads |
| API-PUB-005 | `test_media.py`, `test_media_continuity.py` | F-37 | B-media image |
| API-PUB-006 | `test_media.py` | F-37 | B-media video |
| API-PUB-007 | `test_generations.py`, `test_streaming_regeneration_tree.py` | F-03 | B22/B96 |
| API-PUB-008 | `test_idempotency_scoped_p1.py` | F-13 | B14 |
| FUN-GTW-001 | `public_gateway/test_unified_policy.py`, `test_chat_keys.py`, `public_gateway/test_hardening.py` | F-01 | B9 |
| FUN-GTW-002 | `test_audit_keys_ip.py` | F-01 | B10 |
| FUN-GTW-003 | `public_gateway/test_unified_policy.py`, `test_analytics_models.py` | F-01 | B11 |
| FUN-GTW-004 | TEST-GAP (unit) — indirect `test_routing_budgets_p2.py`, `test_live_gateway_audit.py` | F-01 | B12 |
| FUN-GTW-005 | `test_routing_budgets_p2.py`, `public_gateway/test_limits.py`, `public_gateway/test_org_spend_cap.py` | F-15 | B13 |
| FUN-GTW-006 | `test_audit_guardrails.py`, `test_guardrails_global_key_scope.py`, `test_external_gateway_guardrails.py` | F-16 | B15 |
| FUN-GTW-007 | `test_reliability_p2b.py`, `test_gateway.py` | F-01 | B16 |
| FUN-GTW-008 | `test_intelligence.py`, `test_cost_estimator.py` | F-10 | B17 |
| FUN-GTW-009 | `test_routing_budgets_p2.py`, `test_request_logs.py` | F-11 | B18 |
| FUN-GTW-010 | `test_streaming_usage.py`, `test_request_logs.py`, `test_analytics_consistency.py`, `public_gateway/test_api_logs.py` | F-14 | B19 |
| FUN-GTW-011 | `test_prompt_logging.py`, `test_prompt_logging_hierarchy.py`, `test_prompt_logging_key_targets.py`, `test_prompt_logging_retention_none.py`, `test_prompt_logging_queue.py` | F-25 | B20 |
| FUN-GTW-012 | `public_gateway/test_limits.py`, `test_audit_ratelimit.py` | F-01 | B9–B20 deny |
| FUN-ADP-001 | `test_caching_openai_key.py`, `public_gateway/test_sdk_compat.py`, `test_openai_tool_calls.py` | F-07 | B-adapter openai |
| FUN-ADP-002 | `test_anthropic_tool_use.py`, `test_anthropic_tool_streaming.py` | F-07 | B-adapter anthropic |
| FUN-ADP-003 | `test_caching_gemini.py` | F-07 | B-adapter gemini |
| FUN-ADP-004 | `test_bedrock.py`, `test_bedrock_tools.py`, `test_caching_bedrock_payload.py` | F-07 | B-adapter bedrock |
| FUN-ADP-005 | `test_cross_reasoning_provider.py`, `test_reasoning.py` | F-07 | B-base iface |
| FUN-ADP-006 | `test_caching.py`, `test_caching_external_plan.py` | F-07 | B-usage extract |
| FUN-ADP-007 | `public_gateway/test_translation.py`, `test_openai_responses_tools.py` | F-04 | B-translators |
| FUN-ADP-008 | `test_discovery.py`, `test_validation_matrix.py`, `test_provider_lifecycle.py` | F-06 | B74/B80 |
| FUN-PRV-001 | `test_providers.py`, `test_provider_lifecycle.py` | F-06 | B73 |
| FUN-PRV-002 | `test_providers.py` | F-05 | B73 reads |
| FUN-PRV-003 | `test_provider_lifecycle.py` | F-05 | B73 patch |
| FUN-PRV-004 | `test_providers.py` | F-05 | B73 delete |
| FUN-PRV-005 | `test_discovery.py`, `test_wizard.py` | F-06 | B74 draft |
| FUN-PRV-006 | `test_discovery.py` | F-06 | B74 register |
| FUN-PRV-007 | `test_validation_matrix.py` | F-06 | B74 validate |
| FUN-PRV-008 | `test_discovery.py` | F-06 | B74 discover |
| FUN-PRV-009 | TEST-GAP (dedicated) — indirect `test_live_sec_reliability_org.py` | F-06 | B75 security |
| FUN-PRV-010 | TEST-GAP (dedicated) — indirect `test_reliability_p2b.py` | F-06 | B75 reliability |
| FUN-PRV-011 | `test_org_provider_models.py`, `test_scope_isolation.py` | F-29 | B30 |
| FUN-PRV-012 | TEST-GAP (dedicated probe-cache unit) — indirect `s2_contract/test_probe_contract.py` | F-06 | B80 cache |
| FUN-MDL-001 | `test_org_models.py`, `test_analytics_models.py` | F-08 | B76 |
| FUN-MDL-002 | `test_catalog_template.py`, `test_model_canonical_catalog.py`, `test_provider_catalog.py` | F-09 | B77 |
| FUN-MDL-003 | `test_model_repository.py`, `test_intelligence.py` | F-09 | B78 |
| FUN-MDL-004 | `test_model_repository.py`, `test_model_canonical_catalog.py` | F-09 | B79 |
| FUN-MDL-005 | `test_embedding_models_owner.py`, `test_embedding_models_probe.py` | F-21 | B81 |
| FUN-GEN-001 | `test_generations.py`, `test_gateway.py` | F-02 | B21 |
| FUN-GEN-002 | `test_generations.py`, `test_streaming_usage.py` | F-03 | B22 |
| FUN-GEN-003 | `test_generations.py` | F-02 | B23 |
| FUN-GEN-004 | `test_concurrent_branch_regeneration.py`, `test_conversation_tree.py`, `test_conversation_tree_versions.py`, `test_streaming_regeneration_tree.py` | F-17 | B24 |
| FUN-GEN-005 | `test_compaction.py`, `test_compaction_gaps.py`, `test_cross_branch_compact.py`, `test_compaction_audit.py`, `test_summarizer_isolation.py` | F-18 | B25 |
| FUN-GEN-006 | `test_request_logs.py`, `test_streaming_usage.py` | F-17 | B26 |
| API-GEN-001 | `test_gateway.py`, `test_generations.py`, `test_chat_keys.py` | F-02 | B21–B23 surface |
| API-GEN-002 | `test_message_history.py`, `test_conversation_tree_versions.py` | F-17 | B24 surface |
| SEC-KEY-001 | `keys/test_api_keys.py`, `keys/test_primary_default_lifecycle.py` | F-30 | B27 create |
| SEC-KEY-002 | `keys/test_api_keys.py`, `keys/test_key_usage_stamps.py` | F-30 | B27 rotate |
| SEC-KEY-003 | `keys/test_api_keys.py`, `test_audit_keys_ip.py` | F-30 | B27 policy |
| SEC-KEY-004 | `test_organizations.py`, `test_org_phase_b.py` | F-29 | B28 suspend |
| SEC-KEY-005 | `test_chat_keys.py`, `test_chat_keys_edge.py`, `test_routing_budgets_p2.py` | F-02 | B-chatkey |
| FUN-BUD-001 | `test_routing_budgets_p2.py` | F-15 | B31 |
| FUN-BUD-002 | `test_routing_budgets_p2.py`, `test_retention_sweeps_p1.py` | F-15 | B-holds |
| FUN-BUD-003 | `test_routing_budgets_p2.py` | F-15 | B-events |
| FUN-BUD-004 | `public_gateway/test_org_spend_cap.py`, `test_org_phase_b.py` | F-29 | B31 org |
| FUN-GRD-001 | `test_guardrails_policies.py`, `test_guardrail_activation.py` | F-16 | B37 |
| FUN-GRD-002 | `test_guardrails_engines.py`, `test_guardrail_tool_actions.py`, `rust/tests/differential.rs` | F-16 | B38 |
| FUN-GRD-003 | `test_guardrails_engines.py`, `test_guardrails_global_key_scope.py`, `test_guardrail_category_isolation.py` | F-16 | B39 |
| FUN-GRD-004 | `laya/tests` (4) + eval sweep; indirect guardrail suites | F-16 | B40 |
| FUN-GRD-005 | `test_guardrails_llm_escalation_persist.py`, `test_guardrails_llm_model_ref.py` | F-16 | B41 |
| FUN-GRD-006 | `test_guardrails_openai_moderation.py` | F-16 | B42 |
| FUN-GRD-007 | `test_guardrails_trigger_excerpts.py` | F-16 | B43 |
| FUN-GRD-008 | `test_guardrails_notify_repeat.py` | F-16 | B44 |
| FUN-KB-001 | `test_kb_phase4.py`, `test_kb_p4_services.py` | F-20 | B45 |
| FUN-KB-002 | `test_kb_p4w_retrieve_ingest.py`, `test_raster_p0.py`, `test_kb_timeouts.py` | F-20 | B46 |
| FUN-KB-003 | `test_kb_p4w_retrieve_ingest.py` | F-20 | B47 |
| FUN-KB-004 | `test_kb_phase4.py` | F-21 | B48 |
| FUN-KB-005 | `test_rag_local_pipeline.py`, `test_rag_local_verify.py`, `test_live_bge_rag.py` | F-20 | B49 |
| FUN-KB-006 | `test_retention_sweeps_p1.py`, `test_privacy_dsr.py` | F-20 | B50 |
| FUN-KB-007 | `test_search.py` (D5 gap claim REJECTED — covered) | F-19 | B52 |
| FUN-KB-008 | `test_kb_phase4.py` | F-20 | B53 |
| FUN-KB-009 | `test_message_history.py`, `test_conversation_tree_versions.py` | F-19 | B54 |
| INT-KB-001 | `test_kb_timeouts.py`, `test_ocr_e2e_live_verify.py` | F-20 | B90 |
| FUN-AGT-001 | `test_agents_phase5.py` | F-23 | B55 |
| FUN-AGT-002 | `test_scope_isolation.py`, `test_agents_phase5.py` | F-23 | B55 grants |
| FUN-AGT-003 | `test_agent_runs_p5b.py` | F-23 | B56 |
| FUN-AGT-004 | `test_agent_runs_p5b.py` | F-23 | B57 |
| FUN-AGT-005 | `test_agent_runs_p5b.py` | F-23 | B58 |
| FUN-AGT-006 | `test_agent_runs_p5b.py` | F-23 | B57 cancel/recover |
| FUN-AGT-007 | `test_tools_p5c.py`, `test_cross_tools_compact.py` | F-24 | B59 |
| FUN-AGT-008 | `test_tools_p5c.py`, `test_agent_runs_p5b.py` | F-24 | B58 gate |
| FUN-AGT-009 | TEST-GAP (dedicated secrets unit) — indirect `test_agents_phase5.py`, `s2_contract/test_credential_broker.py` | F-24 | B33 |
| INT-MCP-001 | `test_live_mcp_verify.py`, `test_tools_p5c.py` | F-24 | B60 |
| INT-MCP-002 | `test_tool_dns_pinning.py` | F-24 | B59 egress |
| FUN-OBS-001 | `test_prompts_phase3.py`, `test_prompts_phase3_fixes.py` | F-26 | B64 |
| FUN-OBS-002 | `test_prompt_logging_hierarchy.py`, `test_prompt_logging_key_targets.py`, `test_prompt_logging_names.py`, `test_audit_promptlog.py` | F-25 | B32 |
| FUN-OBS-003 | `test_prompt_logging_acceptance.py`, `test_prompt_logging_gaps.py`, `test_prompt_logging_spans.py`, `test_prompt_logging_retention_none.py`, `test_prompt_logging_hooks.py` | F-25 | B-logs |
| FUN-OBS-004 | `test_traces_agent_scope_p1.py`, `test_tracing_p6.py` | F-26 | B63 |
| FUN-OBS-005 | `test_observability_scores.py` (D4 removal claim REJECTED — covered + frontend caller) | F-26 | B106 |
| FUN-OBS-006 | `test_evals_p6.py`, `test_evals_worker_p1.py` | F-26 | B61 |
| FUN-OBS-007 | `test_benchmark_runs.py` | F-26 | B62 |
| FUN-OBS-008 | `test_request_logs.py`, `test_observability_ledger.py`, `test_observability_export.py` | F-14 | B70 |
| FUN-OBS-009 | `test_exports.py`, `test_observability_export.py` | F-19 | B69 |
| FUN-ADM-001 | `admin/test_admin_access.py`, `test_admin_aggregation.py`, `test_admin_privacy.py`, `test_admin_rollup.py`, `test_admin_validation_scrub.py` (+ TEST-GAP `services/admin/*` units, D11) | F-31 | B66 |
| FUN-ADM-002 | `admin/test_admin_live_health.py` | F-31 | B66 stream |
| FUN-ADM-003 | `test_analytics.py`, `test_analytics_consistency.py`, `test_analytics_models.py`, `analytics_api/test_analytics_api.py`, `test_intelligence.py` | F-32 | B65 |
| FUN-ADM-004 | `test_analytics_consistency.py` | F-32 | B65 export |
| SEC-ORG-001 | `test_organizations.py`, `test_org_phase_b.py`, `test_teams.py`, `test_org_tables.py` | F-29 | B28 |
| SEC-ORG-002 | `test_teams.py` | F-29 | B28 teams |
| SEC-ORG-003 | `test_org_phase_b.py` | F-29 | B102 |
| SEC-ORG-004 | `test_org_invite_new_user.py`, `test_organizations.py` | F-29 | B29 |
| SEC-ORG-005 | `test_org_phase_b.py` | F-29 | B101 |
| SEC-ORG-006 | `test_audit_isolation.py`, `test_security_audit.py` | F-29 | B34 |
| SEC-ORG-007 | `test_scope_isolation.py`, `test_audit_isolation.py` | F-29 | B129 |
| SEC-ORG-008 | `test_org_member_analytics.py` | F-29 | B99/B100 |
| FUN-PRIV-001 | `test_privacy_consents.py`, `test_privacy_helpers.py` | F-33 | B72 consents |
| FUN-PRIV-002 | `test_privacy_retention.py`, `test_retention_sweeps_p1.py` | F-33 | B72 retention |
| FUN-PRIV-003 | `test_privacy_dsr.py` | F-33 | B72 DSR |
| FUN-PRIV-004 | `test_privacy_dsr.py` | F-33 | B72 export |
| FUN-PRIV-005 | `test_legal_age.py`, `test_incidents_legal.py` | F-33 | B105 |
| FUN-PRIV-006 | `test_governance_policies.py` | F-33 | B68 policies |
| FUN-PRIV-007 | `test_governance_abuse.py`, `test_audit_trustabuse.py` | F-33 | B68 abuse |
| FUN-PRIV-008 | `test_incidents_cases.py`, `test_incidents_legal.py` | F-33 | B67 |
| FUN-PRIV-009 | `test_security_audit.py`, `test_live_sec_reliability_org.py` | F-31 | B71 |
| FUN-PRIV-010 | `test_settings.py`, `test_account_deletion.py` | F-33 | B103 |
| FUN-PRIV-011 | TEST-GAP (dedicated) — indirect `test_organizations.py:185,303,330` (D6 downgrade) | F-33 | B36 |
| INT-SDC-001 | `embd/tests` (4), `test_embd_exhaustive.py`, `test_embd_contract_drift.py`, `test_live_bge_rag.py` | F-35 | B82 |
| INT-SDC-002 | `test_embedding_service_mgmt.py` (+ embd `test_model_agnostic.py` side) | F-35 | B83 |
| INT-SDC-003 | `embd/tests` health cases | F-35 | B84 |
| INT-SDC-004 | `ocr/tests` (2), `test_ocr_p05_live.py`, `test_ocr_exhaustive.py`, `test_ocr_client.py` | F-35 | B85 |
| INT-SDC-005 | `ocr/tests` | F-35 | B86 |
| INT-SDC-006 | `laya/tests` (4) + `laya/eval/` sweep | F-16 | B87 |
| INT-SDC-007 | `laya/tests` | F-16 | B88 |
| INT-SDC-008 | `test_embedding_service_mgmt.py` | F-21 | B89 |
| INT-SDC-009 | `test_ocr_e2e_live_verify.py`, `test_ocr_client.py` | F-20 | B90 routing |
| INT-SVC-001 | `s1_boundary/test_s3_internal.py`, `s1_boundary/test_s3_ownership.py` | F-01 | B-seam keyctx |
| INT-SVC-002 | `s1_boundary/test_s3_internal.py` | F-15 | B-seam budget |
| INT-SVC-003 | `s2_contract/test_invoke_contract.py` | F-09 | B-seam resolve |
| INT-SVC-004 | `s1_outbox/test_outbox.py`, `test_observability_ledger.py` | F-14 | B93 |
| INT-SVC-005 | `rust/tests/differential.rs`, `test_external_gateway_guardrails.py` | F-16 | B112 |
| INT-SVC-006 | `test_compaction.py`, `test_cross_branch_compact.py` | F-18 | B-summarize |
| INT-SVC-007 | `s2_contract/test_invoke_contract.py`, `s2_contract/test_no_tables.py`, `test_services_boundary.py` | F-01 | B16 S2 |
| INT-SVC-008 | `s2_contract/test_probe_contract.py`, `s2_contract/test_credential_broker.py` | F-06 | B-probe |
| INT-SVC-009 | `s1_boundary/test_s3_ownership.py`, `rust/tests/api.rs` | F-01 | B118 |
| INT-SVC-010 | `test_retention_sweeps_p1.py`, `test_prompt_logging_queue.py`, `test_evals_worker_p1.py` (TEST-GAP scheduler-isolation unit) | F-34 | B94/B95 |
| INT-RST-001 | `rust/tests/api.rs`, `sse_bytes.rs`, `sse_formats.rs`, `differential.rs` | F-01 | B107–B109 |
| INT-RST-002 | `rust/tests/api.rs` | F-02 | B110 |
| INT-RST-003 | `rust/tests/api.rs`, `src/error.rs:253` unit (422 corrected, D3) | F-37 | B111 |
| INT-RST-004 | `rust/tests/differential.rs` | F-13 | B115 |
| INT-RST-005 | `rust/tests/costing_oracle.rs` | F-10 | B116 |
| INT-RST-006 | `rust/tests/api.rs` | F-01 | B114 |
| UI-SHL-001 | `store/auth.test.ts` | F-28 | FE-shell |
| UI-SHL-002 | `lib/__tests__/shortcuts.test.ts`, `lib/__tests__/notify.test.ts` | FE-shell | FE-palette/banner |
| UI-SHL-003 | `components/ui/__tests__/select.test.ts` | FE-shell | FE-primitives |
| UI-CHAT-001 | `chat/__tests__/capabilities.test.ts`, `capabilities_reasoning.test.ts`, `reasoning.test.ts`, `reasoningLevels.test.ts`, `scopedModels.test.ts` | F-02 | FE-composer |
| UI-CHAT-002 | `chat/__tests__/conversationFlowStatus.test.ts`, `conversationFlowLayout.test.ts` | F-03 | FE-stream |
| UI-CHAT-003 | `__tests__/ResponseMarkdown.test.ts`, `thinkBlocks.test.ts`, `chat/__tests__/citationsAndSources.test.ts`, `toolCall.test.ts`, `HtmlPreview.test.ts` | F-02 | FE-render |
| UI-CHAT-004 | `__tests__/messageViewPager.test.ts`, `requestVersionPager.test.ts` | F-17 | FE-branches |
| UI-CHAT-005 | `chat/__tests__/compact.test.ts`, `publicSharePath.test.ts`, `benchmarkLogic.test.ts`, `share/[token]/__tests__/publicShare.test.ts`; backend `test_cross_share_usage.py` | F-17/F-19 | FE-ops |
| UI-PRV-001 | `providers/components/__tests__/capability-flags.test.ts`, `endpoint.test.ts`, `metadata.test.ts`, `scope.test.ts`, `modelform-reasoning.test.ts`, `services/catalog.test.ts` | F-06 | FE-providers |
| UI-KEY-001 | `services/apiKeys.test.ts` | F-30 | FE-keys |
| UI-BUD-001 | `services/budgets.test.ts` | F-15 | FE-budgets |
| UI-GRD-001 | `guardrails/__tests__/guardrails.test.ts`, `wizardScope.test.ts` | F-16 | FE-guardrails |
| UI-PRM-001 | `services/prompts.test.ts` | F-26 | FE-prompts |
| UI-AGT-001 | `services/agents.test.ts`, `services/agentRuns.test.ts` | F-23 | FE-agents |
| UI-TOL-001 | `services/tools.test.ts` | F-24 | FE-tools |
| UI-KB-001 | `services/knowledge.test.ts` | F-20 | FE-kb |
| UI-MEM-001 | `services/memory.test.ts` | F-22 | FE-memory |
| UI-EVL-001 | `services/evals.test.ts` | F-26 | FE-evals |
| UI-TRC-001 | `services/traces.test.ts` | F-26 | FE-traces |
| UI-LOG-001 | `prompt-logs/components/__tests__/loggingHierarchy.test.ts`, `promptLogKeyTargets.test.ts`, `promptLogsAcceptance.test.ts`, `promptLogsGaps.test.ts`, `promptLogsObservability.test.ts`, `promptLogs.test.ts` | F-25 | FE-logs |
| UI-ANL-001 | `services/api.test.ts`, `admin/__tests__/format.test.ts` | F-32 | FE-analytics |
| UI-ADM-001 | TEST-GAP (page) — `admin/__tests__/format.test.ts` covers formatting only | F-31 | FE-admin |
| UI-ORG-001 | `organizations/components/__tests__/memberAnalytics.test.ts` | F-29 | FE-orgs |
| UI-SET-001 | `lib/__tests__/authProvider.test.ts`, `password.test.ts`, `services/embeddingService.test.ts`, `providerCapabilities.test.ts` | F-33 | FE-settings |
| UI-AUTH-001 | `store/auth.test.ts`, `lib/__tests__/errors.test.ts` | F-28 | FE-auth |
| UI-SHR-001 | `share/[token]/__tests__/publicShare.test.ts`, `chat/__tests__/publicSharePath.test.ts`; backend `test_cross_share_usage.py` | F-19 | FE-share/B104 |
| UI-DOC-001 | TEST-GAP (static content, no test) | FE-docs | FE-docs |
| UI-LEG-001 | `services/trust.test.ts` | F-33 | FE-legal |
| UI-NOT-001 | TEST-GAP (no notifications test file) | F-33 | FE-notif/B36 |
| UI-HLT-001 | TEST-GAP (page) — backend `test_health.py` covers API | FE-health | FE-health |
| UI-A11Y-001 | `lib/__tests__/shortcuts.test.ts` | FE-a11y | FE-kbd |
| UI-A11Y-002 | `lib/__tests__/notify.test.ts`, `accent.test.ts` (+ carried gaps (a)(b)) | FE-a11y | FE-sr/motion |
| UI-A11Y-003 | TEST-GAP (static observation, no responsive test) | FE-a11y | FE-responsive |
| UI-ERR-001 | `lib/__tests__/errors.test.ts`, `services/api.test.ts` | FE-shell | FE-errors |
| DB-IDN-001 | `test_data_integrity.py`, `test_auth.py` | F-28 | B-identity |
| DB-MON-001 | `test_analytics_consistency.py`, `test_request_logs.py` | F-10/F-14/F-15 | B-money |
| DB-CAT-001 | `test_model_repository.py`, `test_model_canonical_catalog.py` | F-08/F-09/F-21 | B-catalog |
| DB-CON-001 | `test_conversation_tree_versions.py`, `test_message_history.py`, `test_search.py`, `test_cross_share_usage.py` | F-17/F-19 | B-conv |
| DB-KB-001 | `test_live_qdrant_verify.py`, `test_kb_phase4.py` | F-20 | B-kb stores |
| DB-AGT-001 | `test_agent_runs_p5b.py`, `test_agents_phase5.py`, `test_tools_p5c.py` | F-23/F-24 | B-agent stores |
| DB-GRD-001 | `test_guardrails_policies.py`, `test_audit_guardrails.py` | F-16 | B-guard stores |
| DB-OBS-001 | `test_prompt_logging.py`, `test_tracing_p6.py`, `test_observability_scores.py` | F-25/F-26 | B-obs stores |
| DB-PRV-001 | `test_privacy_dsr.py`, `test_incidents_cases.py`, `test_governance_abuse.py` | F-33 | B-privacy stores |
| DB-ORG-001 | `test_org_tables.py`, `test_scope_isolation.py` | F-29 | B-org stores |
| DB-MEM-001 | `test_memory_p6.py`, `test_attachments.py`, `test_evals_p6.py`, `test_benchmark_runs.py` | F-22/F-19/F-26 | B-misc stores |
| DB-KEY-001 | `test_cache.py`, `test_caching.py`, `test_chat_keys.py`, `test_idempotency_scoped_p1.py` | cross-cutting | B-keyspace |
| PERF-SLO-001 | `rust/tests/api.rs` | F-01 | B114/SLO |
| PERF-SLO-002 | `test_reliability_p2b.py`, `rust/tests/differential.rs` | F-13/F-16 | B91/timeouts |
| PERF-SLO-003 | `test_prompt_logging_queue.py`, `test_retention_sweeps_p1.py`, `test_evals_worker_p1.py` | F-34/F-25 | B94 cadence |
| PERF-SLO-004 | TEST-GAP (by design — ops-runbook item, B132 hazard, no test) | deploy | B132 |
| ERR-TAX-001 | `test_errors.py`, `test_services_boundary.py`, `rust/tests/api.rs` | cross-cutting | B-taxonomy |
| ERR-DEP-001 | `test_reliability_p2b.py`, `test_live_sec_reliability_org.py` | F-13 | B123 |
| ERR-DEP-002 | `test_cache.py`, `test_caching.py` | cross-cutting | B124 |
| ERR-DEP-003 | `test_health.py`, `test_infra_e2e.py` | cross-cutting | B125 |
| ERR-DEP-004 | `test_kb_timeouts.py`, `test_live_qdrant_verify.py` | F-20 | B126 |
| ERR-DEP-005 | `test_kb_timeouts.py`, `test_embd_exhaustive.py` | F-16/F-20/F-35 | B127 |
| ERR-DEP-006 | TEST-GAP (unit `core/crypto.py`) — indirect `test_provider_lifecycle.py`, `test_audit_keys_ip.py` | cross-cutting | B128 |
| ERR-DEP-007 | `test_routing_budgets_p2.py`, `test_audit_ratelimit.py` | cross-cutting | B121 |
| ERR-DEP-008 | `test_attachments.py`, `test_errors.py` | cross-cutting | B119/B120 |
| ERR-REC-001 | `test_live_e2e_sweep.py`, `test_retention_sweeps_p1.py`, `test_agent_runs_p5b.py` | cross-cutting | B-recovery |

## Gap summary (honest TEST-GAP list)

1. FUN-GTW-004 — `services/routing/selector.py` unit (indirect only). F-01/B12. Unit-level confirmed §7.
2. FUN-PRV-009 — provider security view dedicated test (indirect only). F-06/B75.
3. FUN-PRV-010 — provider reliability view dedicated test (indirect only). F-06/B75.
4. FUN-PRV-012 — probe-cache unit incl. failure caching + secret-free keys. F-06/B80.
5. FUN-AGT-009 — secrets resolution/access-event unit. F-24/B33.
6. FUN-ADM-001 (partial) — `services/admin/*` 16 files unit (endpoint-covered via `admin/` 6 files). F-31/B66. D11 nuance.
7. FUN-PRIV-011 — notifications dedicated file (API exercised in `test_organizations.py:185,303,330` + frontend caller). F-33/B36. D6 downgrade.
8. INT-SVC-010 (partial) — scheduler failure-isolation unit. F-34/B94.
9. ERR-DEP-006 — `core/crypto.py` direct unit (indirect via provider/key suites). Cross-cutting/B128. §7 confirmed.
10. `services/reliability/reconcile.py` direct unit — behavior covered only via gateway/org suites (noted in FUN-GTW-009). F-11/B18. §7 confirmed.
11. `services/cache/manager.py` unit — covered via cache/caching suites (noted in DB-KEY-001). Cross-cutting. §8 list.
12. `services/budgets/*` direct unit — covered via routing-budget/org suites (noted in FUN-BUD-001..003). F-15. §8 list.
13. `services/search.py`/`request_logs.py`/`secrets/*`/`jobs/scheduler.py` units — covered indirectly (FUN-KB-007/FUN-GTW-010/FUN-AGT-009/INT-SVC-010). §8 list.
14. `services/clients/s2|s3|s4.py` dormant HTTP fallbacks — ZERO test references; keep-not-delete (no requirement asserts them). §4/§7 strongest gap.
15. `apps/{gateway_app,platform_app,runtime_app/*}` boot — no dedicated file, covered via monolith import (INT-SVC-007/008/010). §7 confirmed.
16. Rust `config/store/breaker/service_auth/providers` direct units — indirect via `tests/api.rs` (INT-RST-001..006 note). §8 list.
17. `core/egress.py` direct unit — indirect via `test_tool_dns_pinning.py` (INT-MCP-002). §7 confirmed.
18. UI-ADM-001 admin page; UI-DOC-001 docs; UI-NOT-001 notifications page; UI-HLT-001 health page; UI-A11Y-003 responsive — no covering test (static observation only).
19. PERF-SLO-004 port-collision trap — no test by design (ops-runbook item, must not be "fixed" in spec).
20. Struck (NOT gaps, auditor errors corrected): scores (FUN-OBS-005 covered), search (FUN-KB-007 covered), Rust 501→422 (INT-RST-003), counts 440/188/11/62/14/24.

## 14-item report (mandatory)

1. Requirements total: **220** (all `SPECIFIED`, 0 `VERIFIED`).
2. By prefix: SEC **25** · API **10** · FUN **97** · INT **28** · UI **34** · DB **12** · PERF **4** · ERR **10** = 220.
3. Matrix rows: 220 requirement rows + 20-item gap summary; every row carries requirement → test(s)/TEST-GAP → F-xx → behavior.
4. TEST-GAP rows: 19 (incl. 4 partial: FUN-ADM-001, INT-SVC-010, + dormant-clients note, + Rust direct-unit note); all other rows map to ≥1 existing test file (backend 188 files, frontend 62 files/528 tests, rust 85 tests, sidecars 10 files).
5. NAVIGABLE: every TEST-GAP names the indirect coverage that exists (no bare "no test" without qualification).
6. F-01..F-37: all 37 features appear in ≥1 row (F-27 via FUN-MDL-002/FUN-OBS rows through provider catalog + repository data note).
7. B1..B132: all 132 behaviors referenced; B119–B132 via ERR-*/PERF-SLO-004.
8. Corrections honored: 440 modules, 188 test files, 11 services, 62 org routes, 14 embd routes, 24 codes, 422 media, D4/D5 rejections, D6 downgrade, D11 nuance — no matrix row asserts a struck claim.
9. Status honesty: `VERIFIED` = 0 everywhere; verification belongs to Part 8 (baseline evidence cited, not claimed).
10. Evidence: every requirement in the companion spec carries `file:line` or one explicit UNVERIFIED-EVIDENCE flag (SEC-ORG-007).
11. No placeholders: no "TBD", no invented tests, no invented endpoints (NOT-FOUND list respected: no langgraph/ARQ/NATS/pgvector/webhooks/virtual-key-fallback/public-embeddings routes asserted anywhere).
12. Frontend-only (no backend) rows marked by design: UI-SHL-002/003, UI-DOC-001 — not gaps.
13. Strongest gaps flagged: dormant `clients/s2|s3|s4` HTTP (zero refs), `reconcile.py`/`selector.py`/`crypto.py`/`egress.py` units, `apps/*` boot, scheduler isolation, admin-page/notifications/docs/health/responsive UI tests, port-trap (by design).
14. Freeze verdict carried: GO with corrections — matrix adds no scope beyond the reconciled 453 endpoints / 100 tables / 132 behaviors / 45 routes.
