# BOUNDARY & WORST-CASE TESTS (Part 7 — mission §7.3 + §7.4)

ID `BND-xxx` (boundary) / `WST-xxx` (worst case). All values below are read from the
live tree (file:line given); settings-driven values resolve via `backend/src/tollms/core/config.py`
(actual env value asserted at Part 8 runtime — never hardcoded in test).

## §7.3 Boundaries (configured value + where defined)

### Auth / identity limits

| TC ID | REQ | Boundary (value → defined in) | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| BND-001 | SEC-AUTH-011 | `login_max_attempts` / `login_lockout_seconds` → `core/config.py` (settings) consumed at `core/rate_limit.py:116,130` | 1) fail attempts-1 → 401; 2) fail attempts → 423 + Retry-After; 3) wait lockout → success | exact threshold + expiry | EXISTING test_phase2_security.py:121; test_phase2_security.py:140 |
| BND-002 | SEC-AUTH-011 | `auth_rate_limit_attempts` / `window_seconds` → `core/config.py`, bucket `cache/keys.py` `auth_rate_limit`, enforced `rate_limit.py:63` | 1) at limit → allow; 2) limit+1 → 429; 3) window reset → allow; 4) fixed-not-sliding | exact then one-over | EXISTING test_audit_ratelimit.py:168; test_audit_ratelimit.py:183 |
| BND-003 | SEC-AUTH-012 | access 15m / refresh 30d → `core/security.py:109` | 1) access at 14:59 → ok; 2) at 15:01 → 401; 3) refresh single-use | lifetimes exact | EXISTING test_session_hardening.py:144; test_session_hardening.py:153 |
| BND-004 | SEC-AUTH-006 | session cap (oldest evicted) → sessions service | 1) fill to cap → oldest evicted; 2) idle timeout boundary allow/deny | eviction + idle edges | EXISTING test_session_hardening.py:165; test_session_hardening.py:181; test_session_hardening.py:192 |

### Money-path limits

| TC ID | REQ | Boundary (value → defined in) | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| BND-010 | API-PUB-008 | `MAX_KEY_LENGTH=128`, regex `^[A-Za-z0-9:_\-.]{1,128}$` → `services/reliability/idempotency.py:56,58` | 1) 128 chars → ok; 2) 129 → 422; 3) illegal char → 422 | shape exact | EXISTING s2_contract/test_invoke_contract.py:49; rust idempotency.rs:301 |
| BND-011 | API-PUB-008 | `IN_PROGRESS_TTL=600`, `COMPLETED_TTL=86400`, `WAIT_TIMEOUT=30.0` → `idempotency.py:52-54` | 1) concurrent same fp → 409; 2) completed replay within 24h identical; 3) dual submit exactly one charge | exactly-once | EXISTING test_reliability_p2b.py:239; test_reliability_p2b.py:274 |
| BND-012 | FUN-GTW-005/009 | atomic micros buckets; overbudget flag; hard lifetime cap → `services/gateway/limits.py:94`, `public_gateway` hardening | 1) spend at cap-1µ → allow; 2) at cap → 402; 3) concurrent same-scope → independent reconcile | cap exact, loser 429 | EXISTING public_gateway/test_limits.py:204; public_gateway/test_hardening.py:62; test_unified_policy.py:387 |
| BND-013 | FUN-GTW-007 | `FAILURE_THRESHOLD=5`, `OPEN_TTL_SECONDS=30.0`, `MAX_ATTEMPTS=3`, `RETRY_BASE_DELAY=0.2`, `RETRY_MAX_DELAY=2.0` → `services/reliability/breaker.py:91-95`; Rust mirror `breaker.rs:14-18` | 1) 4 fails → closed; 2) 5th → open 30s; 3) half-open single probe; 4) retry only pre-bytes ×3 | Py/Rust identical | EXISTING test_reliability_p2b.py:51; rust breaker.rs:276; breaker.rs:296 |
| BND-014 | FUN-GTW-007 | per-type provider timeouts incl. Bedrock Converse 300s → `breaker.py:106` | 1) slow provider past timeout → ProviderTimeout mapped; 2) never retried post-bytes | timeout taxonomy | EXISTING test_provider_lifecycle.py:68 |
| BND-015 | FUN-GTW-012 | rpm/rph/rpd + tpm/tpd windows → `services/gateway/limits.py` | 1) boundary exact then one-over trips; 2) rollover resets; 3) clamp refunds at zero | window math | EXISTING public_gateway/test_limits.py:67; test_unified_policy.py:320 |

### Guardrail / agent caps

| TC ID | REQ | Boundary (value → defined in) | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| BND-020 | FUN-GRD-002/003 | `MAX_INPUT_CHARS=32*1024` → `services/guardrails/enforcement.py:30`; isolate `timeout_s=12.0` → `:333,415` | 1) 32KiB prompt scanned; 2) 32KiB+1 truncated deterministically; 3) 11.9s eval → verdict; 4) 12.1s → fail-closed | truncation + isolate exact | EXISTING rust guardrails.rs:530; test_guardrails_engines.py:58 |
| BND-021 | FUN-AGT-004 | `max_iterations=10`, `max_tool_calls=10`, `max_cost_usd=1.00`, `max_duration_s=300` → `services/agents/executor.py:48-51` | 1) 10th step ok, 11th stops; 2) $0.99 ok, $1.00 stops; 3) 299s ok, 300s stops | caps exact | EXISTING test_agent_runs_p5b.py:175; test_agent_runs_p5b.py:192; test_agent_runs_p5b.py:208; test_agent_runs_p5b.py:222 |
| BND-022 | FUN-AGT-004 | cost-over check `Decimal(total) >= max` → `executor.py:820` | 1) spend $0.999 → continue; 2) $1.00 → `max_cost_usd` stop | Decimal boundary | EXISTING test_agent_runs_p5b.py:208 |

### Files / context / token / Qdrant limits

| TC ID | REQ | Boundary (value → defined in) | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| BND-030 | FUN-GEN-005 | compaction threshold edges; 20% manual edge; 100% fail-closed → `test_compaction_audit.py:405,417` behavior | 1) just-below → 422; 2) at edge → 202; 3) 100% assembled → fail-closed no oversized send; 4) media reserve bytes-aware | threshold pinned | EXISTING test_compaction_audit.py:405; test_compaction_audit.py:417; test_compaction.py:145 |
| BND-031 | ERR-DEP-008 | `max_upload_mb=25` → `core/config.py:145`; attachment engine `max_bytes` → `services/attachments.py:45`; frontend 25MB + max-count → `ChatComposer.tsx` | 1) 25MB-1 → ok; 2) 25MB+1 → 413 pre-DB; 3) empty/bad mime → 422 | 413 pre-write | EXISTING test_attachments.py:131; test_attachments.py:124 |
| BND-032 | FUN-KB-002/003 | 20MB + `KB_ALLOWED_MIMES` + `validateKbFile` (frontend); `validate_file` (backend `ingestion.py:85`); `top_k` ge=1 le=50 → `api/kb/schemas.py:106`; retrieval `MAX_TOP_K=50` → `retrieval.py:41`; Qdrant clamp `max(1,min(top_k,100))` → `qdrant_store.py:201` | 1) 20MB edge; 2) top_k 1/50/51; 3) Qdrant clamp at 100 | layered bounds | EXISTING test_kb_p4w_retrieve_ingest.py:66; services/knowledge.test.ts:23 |
| BND-033 | INT-SDC-001 | `EMBD_MAX_BATCH_SIZE=32` + bytes cap `_check_bytes:78` → `embd/api/router.py` | 1) batch 32 → ok; 2) 33 → 413; 3) bytes cap edge | batch/bytes exact | EXISTING test_embd_exhaustive.py:169 |
| BND-034 | FUN-KB-002 | `KB_MAX_CHUNK_CHARS=8000` (env, default) → `services/kb/chunking.py:59`; raster DPI/page caps → `test_raster_p0.py:242,258` | 1) 8000-char chunk ok; 2) 8001 splits; 3) page cap enforced | chunking bounds | EXISTING test_raster_p0.py:242; test_kb_p4_services.py:59 |
| BND-035 | FUN-GEN-002 | `FLUSH_EVERY_CHUNKS=10`, `CANCEL_POLL_EVERY=25` → `services/generation.py:80,82`; promptlog `MAX_BODY_CHARS` → `capture.py:31` | 1) flush cadence; 2) cancel observed ≤25 chunks; 3) oversized truncated pre-enqueue | streaming cadence | EXISTING test_generations.py:138; test_prompt_logging_queue.py:77 |
| BND-036 | FUN-OBS-009 | export truncation cap → `test_data_integrity.py:183` behavior; evals `MAX_EMBEDDED_CASES=500` → `services/evals/runner.py:44` | 1) over-cap → `X-Export-Truncated`; 2) 500 cases embedded, 501 truncated flag | honest truncation | EXISTING test_data_integrity.py:183; test_evals_p6.py |
| BND-037 | FUN-OBS-006 | prompt-log request_id/session 128 truncation → `services/prompt_logging/capture.py:108-134`; ledger `session_key` truncation → `test_observability_ledger.py:342` | 1) 129-char ids truncated, never error | truncation, never 500 | EXISTING test_observability_ledger.py:342 |

### Concurrency / timeout / context-window limits

| TC ID | REQ | Boundary (value → defined in) | Steps | Expected | Evidence |
|---|---|---|---|---|---|
| BND-040 | FUN-GEN-001 | one-active lock per (conversation,user) → `generation.py` | 1) 2 concurrent starts → one 201 one 409; 2) loser adopts or 404s cleanly | single winner | EXISTING test_generations.py:241; test_concurrent_branch_regeneration.py:166 |
| BND-041 | FUN-GTW-009 | reservation-key serialization, loser 429 → `limits.py:144` | 1) 2 concurrent spends at cap edge → exactly one wins | no overspend | EXISTING test_org_spend_cap.py:113 |
| BND-042 | SEC-KEY-001 | concurrent ensure single primary → `keys` service | 1) N concurrent ensures → one primary row | idempotent | EXISTING keys/test_primary_default_lifecycle.py:125 |
| BND-043 | INT-SVC-002/006 | internal SLO 50ms → `rust/gateway/src/live.rs:46`; deadline `x-deadline-ms` → `request_context.rs:104` | 1) seam slower than 50ms → caller 503/502; 2) deadline breach → 504 | never hangs | EXISTING rust tests/api.rs:291 |
| BND-044 | PERF-SLO-003 | queue-full drop+metric; worker restart drains; inline fallback → `queue.py` | 1) flood queue → drops counted, request unaffected; 2) worker down → inline fallback | never blocks | EXISTING test_prompt_logging_queue.py:111; test_prompt_logging_queue.py:151; test_prompt_logging_queue.py:214 |
| BND-045 | INT-RST-004 | fingerprint shape stability; 600s/24h/30s/128 → `idempotency.rs:15-17` | 1) Py-identical hashes; 2) boundary replays | mixed-fleet safe | EXISTING rust differential.rs:207; differential.rs:220 |

## §7.4 Worst cases (outages per dependency, replay, races, pool exhaustion, cache corruption/stampede, slow clients, flooding, malicious input, cross-tenant attempts)

Mark: LIVE-ONLY where external providers/keys needed. Never destructive on real data: all outage tests use local fault injection (kill container/port-block/monkeypatch), restores verified, no prod credentials.

| TC ID | REQ | Worst case | Steps (fault → observe → recover) | Expected | Evidence |
|---|---|---|---|---|---|
| WST-001 | ERR-DEP-001 | provider 5xx storm | 1) stub 500s; 2) observe breaker open → 503 fast-fail, half-open single probe; 3) restore → recover | retryable 502/503; no charge | EXISTING test_reliability_p2b.py:51 |
| WST-002 | ERR-DEP-002 | Valkey outage mid-flight | 1) kill Valkey; 2) gateway spend → Postgres fallback; cache tolerant; 3) restart → warm, consistent | slower-correct; never 500 for cache | EXISTING test_cache.py:78; test_audit_ratelimit.py:268 |
| WST-003 | ERR-DEP-003 | Postgres outage | 1) stop PG; 2) writes → 503, reads degraded; 3) restart → outbox replays, no loss | no writes accepted; replay | EXISTING test_infra_e2e.py; test_health.py |
| WST-004 | ERR-DEP-004 | Qdrant outage | 1) stop Qdrant; 2) RAG empty, chat continues; 3) restart → reindex from chunks | ungrounded but live | EXISTING test_kb_timeouts.py; test_live_qdrant_verify.py |
| WST-005 | ERR-DEP-005 | embd/ocr/laya down | 1) stop each; 2) ingest FAILED+retry / guardrail skip / RAG fallback; 3) restart → jobs resume | degraded per matrix | EXISTING test_kb_timeouts.py:23; test_embd_exhaustive.py |
| WST-006 | ERR-DEP-006 | KEK wrong | 1) wrong KEK env; 2) decrypt → 502, ciphertext intact; 3) restore → recovers | no data loss | NEW (TEST-GAP) — indirect test_provider_lifecycle.py |
| WST-007 | ERR-REC-001 | crash mid-run (all services) | 1) kill -9 during run/stream/hold; 2) boot sweep RUNNING→FAILED; holds refunded; partial persisted | resumable, never double-charge | EXISTING test_live_e2e_sweep.py:118; test_evals_worker_p1.py:159 |
| WST-008 | API-PUB-008 | idempotency replay storm | 1) 50 concurrent same fp; 2) single execution, 49× 409-or-replay; 3) one charge | exactly-once under race | EXISTING test_reliability_p2b.py:239 |
| WST-009 | FUN-GTW-009 | spend race at cap | 1) N concurrent at cap edge; 2) exactly one wins, rest 402/429; 3) SUMs exact | no overspend | EXISTING test_org_spend_cap.py:113; public_gateway/test_hardening.py:138 |
| WST-010 | FUN-GEN-001/004 | generation start races | 1) concurrent starts + concurrent regens; 2) single winner; 3) tree gapless | locks hold | EXISTING test_concurrent_branch_regeneration.py:77; test_generations.py:241 |
| WST-011 | FUN-AGT-003 | agent invoke race | 1) concurrent same idem key → same run id | invoke idempotent | EXISTING test_live_sec_reliability_org.py:305 |
| WST-012 | FUN-BUD-002 | hold-expiry race | 1) settle racing reconcile_expire; 2) single transition wins | no double-move | EXISTING s1_outbox/test_outbox.py:132 |
| WST-013 | — | pool exhaustion (DB connections) | 1) saturate pool; 2) requests queue/fail 503 (never corrupt); 3) drain → recover | backpressure, no corruption | NEW (Part 8; fault-inject pool size=1 + burst) |
| WST-014 | DB-KEY-001 | cache corruption (garbage counters/keys) | 1) write garbage/unparsable counters; 2) treated as unknown → fail-open/deny-safe; 3) restart cold counters allow | garbage never authorizes spend | EXISTING test_audit_ratelimit.py:305; test_audit_ratelimit.py:322 |
| WST-015 | — | cache stampede (thundering herd) | 1) cold cache + burst identical spend/catalog reads; 2) single-flight or bounded recompute; 3) no overspend/duplicate vendor storms | herd absorbed | NEW (Part 8; burst N=100 cold-cache reads, assert single vendor call / serialized spend) |
| WST-016 | API-PUB-007 | slow client / disconnect flood | 1) slow-read SSE client; 2) disconnect mid-stream; 3) partial persists, no error event, no leak | backpressure + CancelledError unwrap | EXISTING test_generations.py:187; test_streaming_usage.py:269 |
| WST-017 | FUN-GTW-007 | provider slow-drip (stream stall) | 1) first byte then stall past idle; 2) `StreamInterrupted` → FAILED + partial; 3) no retry | stall detected | NEW (Part 8; stall-injecting stub; cf. test_generations.py:266) |
| WST-018 | — | request flooding (all planes) | 1) burst auth/public/ingest/intake; 2) 429s with Retry-After; 3) legit traffic recovers | intake burst-limited | EXISTING test_phase2_security.py:98; test_incidents_cases.py:115; test_email_verification.py:237 |
| WST-019 | SEC-* | malicious input battery | 1) SSRF literals/redirects/DNS-rebind; 2) prompt-injection stays data; 3) malicious uploads rejected never indexed; 4) XSS/security shapes blocked | attack stays data/denied | EXISTING test_live_sec_reliability_org.py:94; test_live_sec_reliability_org.py:169; test_live_mcp_verify.py:166 |
| WST-020 | SEC-ORG-007 | cross-tenant sweep | 1) for every org-scoped route, foreign id → 404; 2) Qdrant filter tenant-pinned; 3) export excludes foreign | uniform 404 | EXISTING test_scope_isolation.py; test_live_qdrant_verify.py:233 |
| WST-021 | ERR-DEP-007 | clock skew ±5m | 1) skew Valkey/PG clocks; 2) window edges bounded double-count; 3) NTP restore → self-heal | bounded edges | EXISTING test_audit_ratelimit.py:168 |
| WST-022 | FUN-GTW-006 | guardrail bridge failure under load | 1) kill bridge mid-pipeline; 2) fail-CLOSED block + trigger row; 3) restore → allow | closed under failure | EXISTING test_guardrails_engines.py:87 |
| WST-023 | INT-SVC-004 | outbox relay outage | 1) break relay; 2) events park, alerted, never lost; 3) restore → exactly-once delivery | poison-park | EXISTING s1_outbox/test_outbox.py:146; s1_outbox/test_outbox.py:162 |
| WST-024 | PERF-SLO-004 | port-collision trap | Documented only: orchestrator stops monolith before platform-workspace. No start-both test (would bind-fail by design). | runbook item | TEST-GAP by design |

## LIVE-ONLY index (external provider/keys; never destructive on real data)

- TC-KB-005-01, test_live_bge_rag.py:190, test_live_embedding_verify.py — real embd weights/BGE; read-only vectors.
- TC-MCP-001-01 live slice test_live_mcp_verify.py — loopback + mock transports only.
- TC-PRI-009-01 thin slice test_live_sec_reliability_org.py — no prod creds; masked-only assertions.
- TC-SDC-001-01 live corpus test_embd_exhaustive.py; OCR live test_ocr_p05_live.py — local sidecars, no external calls.
- WST-019 live sweep test_live_sec_reliability_org.py — attack battery against local stack.

## Report (this file)

1. BND cases: **27** with configured value + defining file:line each.
2. WST cases: **24** covering all 7 dependency outages + replay/races/pool/cache/slow/flood/malicious/cross-tenant.
3. Settings-driven values (login attempts, rate limits, upload MB) flagged for Part 8 runtime assertion — never hardcoded.
4. Py/Rust parity constants (breaker, idempotency, costing) each have differential/oracle anchors.
5. LIVE-ONLY marked; no destructive ops on real data anywhere.
6. Gaps requiring new Part 8 tests: WST-013 (pool exhaustion), WST-015 (stampede), WST-017 (slow-drip) + BND settings-value pins.
