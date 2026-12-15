# BACKEND COMPLETE FEATURE INVENTORY (132 behaviors, code-evidenced)

Format per behavior: WHAT / WHY / WHO / PRE / IN (valid+invalid+defaults) / STATE (DB+cache) /
EXT / OUT / ERR / RETRY+CANCEL / RECOVERY / PERM / EDGE. All file:line observed.

## F1 AUTH & SESSIONS (8 behaviors)

- **B1 signup** (`api/auth/router.py:65`): WHAT create user+verify token WHY gate access WHO anonymous
  PRE valid email+password IN email regex, pw policy; invalid→422; default unverified STATE users row +
  Valkey `verify_email:{hash}` (`cache/keys.py:93`) EXT SMTP verify mail OUT 201 AuthResponse ERR 409
  duplicate RETRY none CANCEL n/a RECOVERY resend (`router.py:109`) PERM none EDGE enumeration-safe
  generic success (`router.py:242` forgot-password always 200).
- **B2 email verify** (`:89`): WHAT flip verified WHY unlock login WHO token holder PRE token unexpired
  IN token valid; tampered→401 STATE users.verified + session issue EXT none OUT VerifyResponse ERR 401/410
  RETRY none RECOVERY resend PERM none EDGE replay → idempotent success.
- **B3 confirm-age** (`:98`): WHAT legal age gate WHO user PRE unverified-minor IN dob/confirm; false→403
  `AgeConfirmationRequiredError` (`exceptions.py:130`) STATE users.age_confirmed EXT none OUT VerifyResponse
  ERR 403 RETRY none PERM self EDGE tested `test_legal_age.py`.
- **B4 login** (`:120`)+lockout: WHAT credential check + session WHO user PRE verified+active IN email+pw;
  wrong→401 STATE Valkey `login_attempts:{digest}` (`keys.py:107`), lockout `check_login_lockout`
  (`rate_limit.py:98`) EXT none OUT access+refresh (httpOnly `ACCESS_COOKIE`) ERR 401/423 locked/403 deleted
  (`AccountPendingDeletionError:121`) RETRY none RECOVERY forgot-flow PERM `require_active_user:96` EDGE
  OAuth users have no pw → 401 with hint.
- **B5 google OAuth** (`:132,:143`): WHAT code→user WHO google holder PRE valid state (`oauth_state` key
  `:97`) IN code+state; mismatch→401 STATE users (provision) + sessions EXT google tokeninfo OUT AuthResponse
  ERR 401/502 RETRY none PERM none EDGE new-user provision vs link by email.
- **B6 refresh/logout** (`:181,:201`)+revoke-all (`api/security/router.py:45`): WHAT rotate/revoke WHO session
  holder PRE refresh cookie valid IN token; reused→401 STATE Valkey `session:{id}` (`keys.py:84`) delete
  EXT none OUT 200/new pair ERR 401 RETRY none RECOVERY re-login PERM self; admin revoke-all
  (`platform_admin_required:155`) EDGE concurrent refresh → single-use rotation race → loser 401 (by design).
- **B7 password reset** (`:242-:260`): WHAT token-then-reset WHO email owner PRE account exists IN email always-200;
  token+new pw; weak→422 STATE password_reset_tokens row (single-use, hashed) EXT SMTP OUT GenericSuccess
  ERR 401/410 RETRY none RECOVERY re-request PERM self EDGE token reuse → 401.
- **B8 restore/me** (`:218,:223`): WHAT soft-delete restore + profile WHO user PRE deleted<retention IN restore flag
  STATE users.deleted_at null EXT none OUT UserRead ERR 404/410 PERM self EDGE after retention purge → 404
  (`purge_audit` row, `models/purge_audit.py:19`).

## F2 PUBLIC GATEWAY PIPELINE (12 behaviors — the money path)

Reference impl: `api/public_gateway/service.py`; routes `router.py:218-331`; Rust mirror `routes.rs`.

- **B9 key auth** (`service.py:258`): WHAT Bearer→KeyContext WHY every /v1 call metered WHO key holder PRE key
  exists+active IN `Authorization: Bearer tollms_*` or `x-api-key`; bad→401 STATE Valkey ctx cache
  (`api_keys/keys.py:148`), tombstone check (`:189`), `last_used` touch (`request_logs.py:53`) EXT none OUT
  KeyContext (owner, orgs, policy, routing) ERR 401 RETRY none PERM key scope EDGE tombstoned key → 401 even
  with warm cache.
- **B10 IP allow-list** (`service.py:220`+`gateway/key_policy.py:66`): WHAT CIDR match WHY stolen-key containment
  WHO key PRE rules configured IN client IP from `policy_client_ip:133` (XFF-aware); spoofed XFF ignored —
  only trusted proxy range STATE none EXT none OUT allow/deny ERR 403 RETRY none PERM key owner config EDGE
  IPv4-mapped IPv6 normalized (`_match_network:55`).
- **B11 model allow-list + capability gate** (`service.py:514,538`): WHAT key may use (provider,model,endpoint)
  WHY plan enforcement WHO key PRE model registered IN model label; unknown→404 `ModelNotFoundError:159`;
  image endpoint on text-only→422 `ModelNotCapableError:199` STATE none EXT none OUT resolved triple ERR
  404/422 RETRY none PERM per-key `model_permissions` EDGE reasoning flags rejected unless capable
  (`_reasoning_requested:525`).
- **B12 routing + audit** (`service.py:430`,`routing/selector.py:82`): WHAT strategy pick (cost/latency/pinned)
  WHY cheapest-valid WHO key PRE routing config or default IN strategy default `cheapest`; unknown→default
  STATE `routing_decisions` row EXT none OUT (provider,model) + audit event ERR none (fallback default) RETRY
  n/a PERM key owner EDGE catalog-stale pin → 404 surfaces at validate, not select.
- **B13 budget reserve** (`service.py:469`+`budgets/holds.py:69` `pools.check_pools:139`): WHAT pre-auth hold of
  estimated cost WHY no overspend WHO key PRE pools configured IN `estimated_cost` (`service.py:303` estimator;
  unpriced→NULL-cost path, never zero `:330-360`) STATE `budget_holds` row (TTL) + Valkey reservation key
  (`limits.py:144` Py / `limits.rs:99` Rust) EXT none OUT hold id ERR 402/429 (`_denied_result:203`) RETRY none
  (fail fast) CANCEL n/a RECOVERY `reconcile_expired:202` sweeps stale holds PERM pool scope (key/user/org)
  EDGE estimate≪actual → settle adjusts, never blocks.
- **B14 idempotency claim** (`service.py:895`+`reliability/idempotency.py:125`): WHAT exactly-once per
  (`key_id`, `Idempotency-Key`) WHY no double-charge WHO client PRE header ≤128 chars (`valid_key_shape:86`)
  IN key valid; fingerprint mismatch (`fingerprint:94`)→new claim STATE Valkey IN_PROGRESS 600s / COMPLETED 24h
  EXT none OUT replay (`replay_response:235`) or proceed ERR 409 (`conflict_in_progress:246`) RETRY client polls
  `wait_for_result:189` 30s PERM key-scoped EDGE fingerprint covers model+messages+params (not request_id).
- **B15 guardrail pre** (`service.py:780`+`guardrails/enforcement.check_pre:41`): WHAT scan prompt WHY block
  secrets/PII/injection WHO key PRE policies assigned IN text; matched→block/redact STATE `guardrail_triggers`
  row (`enforcement.py:235`) EXT laya `POST /evaluate` (`laya/app.py:101`) + OpenAI moderation, 12s isolate
  timeout (`:333`) OUT allow/redact/block ERR block→403/423; bridge down→fail-CLOSED (`:361`) RETRY none
  PERM global+key scope (`test_guardrails_global_key_scope.py`) EDGE `policy_allows_pre` (`evaluation.py:264`).
- **B16 S2 dispatch** (`service.py:1120`+`dispatch.call_endpoint:19` / Rust `providers.rs`): WHAT provider call
  WHY inference WHO service PRE breaker closed (`allow:185`) IN canonical messages+tools STATE breaker counters
  EXT provider HTTPS via `core.egress` proxy OUT `ChatResult` (text+tokens+tool_calls) ERR ProviderError
  502/timeout (`provider_timeout:114` per-type) RETRY `run_with_retry:135` pre-bytes only; NEVER post-bytes
  (Rust BUG-6 comment `routes.rs:1022`) CANCEL client disconnect → CancelledError unwrapped, no error event
  (`invoke.py` stream path) RECOVERY breaker half-open after 30s (`breaker.rs:15`) PERM service identity
  EDGE streaming vs non-streaming split (`invoke.py:52` gate).
- **B17 usage finalize + costing** (`service.py:330`+`gateway/costing.calculate:82`): WHAT tokens→USD WHY billing
  WHO system PRE provider usage (or estimate) IN provider tokens; missing→`_estimate_tokens:289` heuristic STATE
  none yet EXT none (repo prices pinned `pricing_pin:203`) OUT CostBreakdown; unpriced→NULL (never 0) ERR none
  RETRY n/a PERM n/a EDGE cache_read/write + reasoning tokens priced separately (`UsageTokens:49`).
- **B18 budget settle + spend record** (`service.py:445`+`limits.record_usage` / `key_policy.reconcile_chat_usage:288`):
  WHAT hold→actual, spend buckets WHY ledger truth WHO system PRE hold exists IN actual cost; over→draw extra
  STATE hold SETTLED, `budget_events`, Valkey daily/monthly/model/org keys (`limits.py:94-153`), usage aggregates
  EXT none OUT settled ERR settle failure→best-effort log (never fails request) RETRY `relay_forever:90`
  PERM n/a EDGE `purge_terminal`/`purge_old_events` retention (`holds.py:171`, `pools.py:233`).
- **B19 request ledger** (`service.py:370`+`request_logs.record:76` / Rust `routes.rs:629`): WHAT durable row per
  call WHY audit/billing WHO system PRE outcome known IN entry (tokens,cost,latency,model); invalid→drop+log
  STATE `request_logs` (+`api_request_logs` via S3 seam `clients/s3.py:125`) or outbox (`append_best_effort:75`)
  EXT none OUT row id ERR never raises (best-effort) RETRY outbox relay PERM admin-read EDGE export path
  (`record_export:110`).
- **B20 promptlog capture** (`service.py:829`+`prompt_logging/queue.py`): WHAT async prompt+completion store WHY
  compliance/debug WHO system PRE resolution allows (hierarchy settings→key target→override) IN text; PII
  redacted STATE `prompt_logs` (batch writer) EXT none OUT queued id ERR queue-full→drop+metric (never blocks)
  RETRY none PERM `prompt-logs` readers EDGE retention purge (`retention.py`, `test_prompt_logging_retention_none.py`).

## F3 IN-APP CHAT GENERATIONS (6)

- **B21 start generation** (`gateway/router.py:70`+`generation.manager.spawn:432`): WHAT background task per
  (conversation,user) lock WHY one-active-per-conversation WHO user PRE conversation owned+no active gen
  (`is_active:342`) IN model+messages; active→409 STATE `generation_runs` QUEUED/RUNNING + Valkey state
  (`_cache_write_state:342`) EXT none OUT generation_id ERR 404/409 RETRY none CANCEL B22 PERM conversation
  owner/org EDGE restart sweep (`sweep_stale_running:1030`, lifespan boot) marks orphans FAILED.
- **B22 stream + cancel** (`router.py:83,102,113`+`manager._run:460`,`_flush:525`): WHAT SSE chunks + cancel flag
  WHY live UX WHO user PRE running IN offset/cursor; cancel→`request_cancel_flag:384` STATE progress rows
  (`save_progress:190`) + subscriber queues (`subscribe:404`) EXT provider stream OUT SSE `data:` chunks +
  terminal payload (`_terminal_payload:978`) ERR `StreamInterruptedError:190` mid-stream→FAILED+partial persist
  RETRY none post-bytes CANCEL cooperative (`_cancellable_stream:917`) RECOVERY `_finish_cancelled:579` persists
  partial PERM owner EDGE thinking blocks observed (`_observe_thinking:264`) with duration (`:277`).
- **B23 finish paths** (`manager._finish_completed:567`/`_finish_failed:595`): WHAT terminal write WHY exactly-once
  row WHO system PRE task done IN result/error STATE `save_terminal:201` once (guarded) + cache clear
  (`_cache_clear_state:366`) + `_breaker_done:554` EXT none OUT terminal event ERR persist fail→log+retry once
  RETRY no RETRY of provider; single persist retry PERM n/a EDGE `_Price:617` NULL-safe; promptlog+guardrail-post
  hooks (`:690,:735`) never break finish.
- **B24 regenerate/branches** (`messages/router.py:78` + `conversations/router.py:109,124,130,140,152`):
  WHAT sibling/child versions, tree, path select WHY non-destructive edit WHO user PRE message owned IN
  message_id; bad→404 STATE `message_versions` + active path pointer EXT none OUT new generation/version ERR
  404/409 RETRY none PERM owner EDGE concurrent regen → 409 (`test_concurrent_branch_regeneration.py`).
- **B25 compaction** (`conversations/router.py:140` + `internal /summarize:83`): WHAT summarize→new root WHY
  context window WHO user/service PRE long thread IN threshold default; forced flag STATE new compacted messages
  EXT S4 summarize seam OUT CompactResponse ERR 502 on model fail RETRY once PERM owner EDGE gaps audited
  (`test_compaction_gaps.py`, `test_cross_branch_compact.py`).
- **B26 token/cost totals** (`conversations/:84` usage, `request_logs.totals:126`): WHAT per-conversation rollups
  WHY budgets UI WHO user PRE any STATE read aggregates + live Valkey (`usage_totals` key `:69`) EXT none OUT
  UsageTotals ERR none RETRY n/a PERM owner EDGE live+historical merge double-count guarded by generation_id.

## F4 KEYS / BUDGETS / ORGS (10)

- **B27 key lifecycle** (`keys/router.py:65-179` 13 routes + `keys.py:34-441`): WHAT create/list/rotate/policy/
  ip-rules/model-permissions/analytics/routing WHY least-privilege WHO owner/admin PRE org membership IN raw key
  shown ONCE at create (`KeyCreated`); rotate invalidates old+tombstone (`write_tombstone:166`) STATE api_keys
  rows + Valkey ctx (`invalidate_context:154`) EXT none OUT masked reads ERR 404/409 RETRY none PERM owner or
  org manager EDGE cache-tombstone race → tombstone wins (`_is_tombstoned:189` checked first).
- **B28 org CRUD + members/teams** (`orgs/*` 60 routes, `organization.py:57-111`): WHAT orgs/memberships/teams/
  permission-sets WHY multi-tenant WHO owner PRE invite accept IN roles owner/admin/member/suspended
  (`members/router.py:26-40` suspend/resume) STATE memberships+teams+sets EXT SMTP invites OUT OrgRead/MemberRead
  ERR 403/404/409 RETRY none PERM matrix enforced in service (`guards.py`, `audit_registry.py`) EDGE leave-last-
  owner blocked; suspension revokes keys (`_assignee_active:353`).
- **B29 invitations** (`invitations/router.py:27-109` 10 routes): WHAT email+token flows incl. new-user accept
  WHY onboarding WHO inviter PRE team/org exists IN token; expired→410 STATE invitations + membership on accept
  EXT SMTP OUT InvitePreview/AcceptNew ERR 404/410/409 RETRY resend (`:66`) PERM inviter role EDGE token accept
  races → unique membership constraint wins.
- **B30 org providers/models** (`providers/router.py:21-93` 10): WHAT BYOK per org WHY data isolation WHO org admin
  PRE org exists IN credentials encrypted (`core.crypto.encrypt`); validate-before-save STATE providers+models
  rows EXT provider validate+discover OUT Provider/ModelRead ERR 502 invalid creds (`sanitize:49` scrubs secrets)
  RETRY none PERM org admin EDGE probe cached (success+failure) — S2 `probe.py:80`.
- **B31 budget pools** (`budgets/router.py:17-55` + `pools.py`): WHAT caps per key/user/org+windows WHY spend control
  WHO admin PRE none IN micros arithmetic (`usd_to_micros:37`); window `window_start:42` STATE pools+events EXT
  none OUT PoolRead/balance (`pool_balance_micros:223`) ERR 422 bad window RETRY n/a PERM admin EDGE reset events
  (`record_reset:215`) immutable history.
- **B32 prompt-log governance** (F1 list; hierarchy `resolution.py`): WHAT settings→key-target→override WHY
  compliance WHO admin PRE none STATE 4 tables EXT none OUT effective config ERR 404 PERM admin EDGE retention
  none-mode drops payload but keeps metadata (`test_prompt_logging_retention_none.py`).
- **B33 secrets** (`agents/router.py` secrets_router + `secrets/*`, `models/secrets.py:36-120`): WHAT versioned
  credentials for agents/tools WHY rotation WHO owner PRE org scope IN value encrypted; versioned rows STATE
  secrets+versions+access_events EXT none OUT masked reads ERR 404 RETRY none PERM org role EDGE every resolve
  writes access event (audit).
- **B34 audit log** (`orgs/audit/router.py:17`, `common/audit*.py`, `security_audit` table): WHAT who-did-what
  WHY compliance WHO system PRE any mutation IN actor+action STATE audit_logs/security_audit rows EXT none OUT
  filtered list ERR none PERM admin EDGE `request_started/finished` counters (`admin/activity.py`) never raise.
- **B35 rate limiting** (`core/rate_limit.py:63-141` + `test_audit_ratelimit.py`): WHAT fixed-window per
  scope+login lockout WHY abuse WHO all PRE Valkey up (else fail-open for auth? fail-closed for gateway)
  IN limits per scope; exceeded→429 STATE Valkey windows EXT none OUT 429+Retry-After ERR none RETRY client
  backoff PERM n/a EDGE clock-window bucket (`_bucket` in limits.py:106).
- **B36 notifications** (`notifications/router.py:17-33` 4): WHAT unread/read-all WHY UX WHO user PRE none STATE
  notifications rows EXT none OUT list+count ERR none PERM self EDGE GAP: no test file.

## F5 GUARDRAILS (8)

- **B37 policy CRUD + lifecycle** (`guardrails/router.py:52-226` 21): WHAT policies/rules/evaluators/triggers
  WHY safety config WHO admin PRE org scope IN category sets; invalid→422 STATE 5 tables EXT none OUT PolicyRead
  ERR 404/409 PERM admin EDGE template→policy (`from-template/:72`), clone (`:161`), enable/disable (`:168,:175`).
- **B38 deterministic scan** (`deterministic.py:53-190` + Rust `:76-231`): WHAT regex/structural scans WHY zero-cost
  first pass WHO pipeline PRE text present IN secrets/PII/injection/tool-action/unsafe patterns STATE none (pure)
  EXT none OUT findings[] (category,severity,confidence) ERR none (never raises) PERM n/a EDGE parity oracle
  `differential.rs` keeps Py/Rust identical.
- **B39 evaluator chain** (`evaluation.py:26-272`): WHAT ordered evaluators→verdict WHY layered defense WHO pipeline
  PRE policy allows stage (`policy_allows_pre/post:264,268`) STATE trigger rows on match EXT jev/llm/moderation
  OUT action allow/redact/block + confidence ERR evaluator timeout→fail-closed (12s isolate `:333`) PERM n/a EDGE
  severity/action rank (`:275,:279`) picks worst.
- **B40 laya classify** (`guardrails/laya.py`→`laya/app.py:101`): WHAT MoE text categories WHY cheap ML verdict WHO
  pipeline PRE sidecar ready (`/ready:92`) IN text+categories STATE none EXT HTTP laya:8001 OUT RawResult→mapped
  action ERR down→evaluator skipped (deterministic still enforced) / escalate RETRY none PERM service EDGE warmup
  preload (`engine.py:99-106`).
- **B41 llm escalate** (`guardrails/llm.py` + `test_guardrails_llm_escalation_persist.py`): WHAT model second opinion
  WHY ambiguous cases WHO pipeline PRE `_needs_escalation:137` IN excerpt (truncated, `truncated:42`) STATE trigger
  persisted EXT provider call OUT verdict ERR fail→fail-closed PERM n/a EDGE model ref pinning
  (`test_guardrails_llm_model_ref.py`).
- **B42 moderation + jev** (`openai_moderation.py`, `jev.py:18-87` validate): WHAT vendor API + JSON-schema eval
  WHY coverage WHO pipeline/admin-test PRE creds configured IN config validate (`credentials/validate:86`)
  STATE evaluator configs EXT OpenAI mod API OUT findings ERR 502 mapped (`ValidationError`→502) PERM admin EDGE
  blocked literals (`_looks_like_blocked_literal:18`).
- **B43 test + triggers** (`router.py:182` test, `:109,:132` triggers): WHAT dry-run policy + trigger inbox WHY safe
  tuning WHO admin PRE policy exists IN sample text STATE none on test; trigger rows on live OUT TestResult/TriggerRead
  ERR 404 PERM admin EDGE excerpts truncated (`test_guardrails_trigger_excerpts.py`).
- **B44 notify repeat** (`notify.py` + `test_guardrails_notify_repeat.py`): WHAT alert on block WHY ops WHO system PRE
  block event STATE notification/dedup EXT SMTP/webhook OUT sent ERR best-effort PERM n/a EDGE repeat suppression
  window.

## F6 KB / RAG / MEMORY (10)

- **B45 KB lifecycle** (`kb/router.py:34-80`): WHAT bases CRUD WHY corpus isolation WHO owner PRE org scope STATE
  knowledge_bases rows EXT none OUT KBRead ERR 404 PERM owner EDGE default retrieval config seeded.
- **B46 document ingest** (`:107` + `ingestion.ingest_document:370`): WHAT upload→extract→chunk→embed→index WHY
  searchable docs WHO owner PRE `validate_file:85` (type/size) IN pdf/md/txt/images; unsupported→422
  `FileNotSupportedError` STATE kb_documents+chunks+ingest_jobs + Qdrant points + `kb_chunk_embeddings` EXT
  ocr sidecar (pdf pages `_pdf_page_texts:172`, `_assign_ocr_text:185`), embd sidecar OUT DocumentUploadOut (job id)
  ERR 413/422/502 RETRY job retry w/ idempotent store (`IdempotentJobStore:444`) PERM owner EDGE raster path for
  scanned pdf (`raster.py`, `test_raster_p0.py`).
- **B47 reindex/retrieve-test** (`:158,:221` + `retrieval.retrieve_test:188`): WHAT rebuild vectors / dry-run search
  WHY model change/debug WHO owner PRE docs exist IN top_k default; bad→422 STATE refreshed embeddings EXT embd
  OUT ReindexOut/RetrieveTestOut ERR 502 PERM owner EDGE measured `_ms:184` latency reported.
- **B48 embedding migration** (`:178-213` 5-step + `embedding_mappings` 3 tables): WHAT dual-write→cutover→
  rollback→retire WHY zero-downtime model swap WHO owner PRE target model ready STATE migration rows + dual
  `kb_chunk_embeddings` EXT embd OUT MigrationRead ERR mid-state resumable RETRY resume PERM owner EDGE rollback
  restores read path in one update.
- **B49 RAG assemble** (`rag.assemble_context:74`, `select_kbs:42`, `retrieve_and_assemble:139`): WHAT top-k→prompt
  context WHY grounded answers WHO pipeline PRE KB bound to agent/key IN query+filters (`validate_filters:79`)
  STATE none (read) EXT Qdrant+embd OUT AssembledContext+citations ERR empty→empty context (never blocks chat)
  RETRY none PERM binding scope EDGE attribution (`attribute_usage:123`) writes usage split.
- **B50 sweeper/purge** (`sweeper.py`, `kb/purge.py` backends registered in lifespan): WHAT orphan/GDPR cleanup WHY
  hygiene WHO scheduler PRE retention due STATE deletes vectors+rows + `purge_audit_log` EXT none OUT counts ERR
  best-effort PERM system EDGE `test_kb_timeouts.py` bounds.
- **B51 memory facts** (`memory/router.py:26-80` 6): WHAT long-term facts CRUD+recall WHY personalization WHO user
  PRE conversation context IN fact text; dup→merge STATE memory_facts + `memory_fact_embeddings` EXT embd OUT
  MemoryRead/recall-preview ERR 404 PERM owner EDGE correct-flow (`:71`) versions fact; expiry sweep
  (`memory_expiry.py`).
- **B52 search index** (`services/search.py:34-105`, `search/router.py:18,47`): WHAT FTS over conversations WHY find
  chats WHO user PRE message written (sync index on write) STATE conversation_search_index rows EXT none OUT
  SearchResponse ERR none PERM owner-scope EDGE GAP: no test; invalidation `_invalidate:26` on delete.
- **B53 evals of retrieval** (`kb/eval.py`, `evals/embedding_eval.py`, `ocr_eval.py`): WHAT recall@k scoring WHY
  quality WHO owner PRE dataset STATE eval runs EXT embd/ocr OUT metrics ERR none PERM owner EDGE fixtures
  (`evals/fixtures.py`).
- **B54 generation_runs lineage** (`message_history.py:16-38`): WHAT version+run rows WHY audit/debug WHO system
  PRE generation STATE message_versions+generation_runs EXT none OUT history (`messages/:27`) ERR none PERM owner
  EDGE `test_message_history.py`, `test_conversation_tree_versions.py`.

## F7 AGENTS / TOOLS / MCP (10)

- **B55 agent lifecycle** (`agents/router.py:37-207`): WHAT agents+versions+publish/rollback/archive+grants WHY
  reusable behaviors WHO owner PRE org scope IN config schema; bad→422 STATE agents+versions+bindings+grants EXT
  none OUT Agent/Version/GrantRead ERR 404/409 PERM owner EDGE run reads scoped (`test_scope_isolation.py`).
- **B56 run create/invoke** (`agent_runs/:44,:62` + `executor.create_run:189`): WHAT queued run WHY async work WHO
  user/service PRE agent published+grants allow IN idempotency `run_by_key:127` (dup→same run) STATE agent_runs row
  EXT none OUT RunOut 202 ERR 402 cap / 403 grant / 409 active RETRY none PERM grant scope EDGE test-run sandbox
  (`:44`).
- **B57 run loop** (`executor.run_loop:653`): WHAT think→tool→observe→finish WHY autonomy WHO system PRE run queued
  STATE steps rows (`append_step:284`/`finish_step:308`) EXT gateway model calls (`build_gateway_model_call:452`)
  + tools OUT final RunOut ERR caps stop (`caps_stop:474`), cost over-stop (`_over_cost:812`), org-exit stop
  (`_org_still_member:826`) RETRY none (run is the retry unit) CANCEL `cancel_run:381` PERM run scope EDGE stuck
  runs `recover_run:848` reaps.
- **B58 approvals** (`tools/router.py:108,117` + `executor.park_for_approval:532`/`decide_approval:623`): WHAT
  human-in-loop WHY risky tools WHO approver PRE binding `requires_approval:176` STATE agent_approvals rows EXT
  none OUT parked→approved/rejected run ERR 404/409 PERM approver role EDGE list/get (`:589,:610`).
- **B59 tool invoke** (`tools/:99` + `registry.invoke:252`): WHAT HTTP/MCP tool call WHY extensibility WHO user/agent
  PRE credential bound (`_credential_for:231`) + org member (`_org_member:152`) IN args validated
  (`validate_args:87`, `args_hash:143` replay) STATE tool_invocations audit (`_audit:186`) EXT egress HTTP OUT
  InvocationResult ERR 422 schema / 502 tool-down RETRY none (tool-defined) PERM tool scope EDGE security screen
  (`tools/security.py`).
- **B60 MCP servers** (`mcp_router :128-176` + `mcp.py` transports): WHAT register+discover WHY tool ecosystem WHO
  owner PRE reachable server IN config; bad→502 STATE mcp_servers rows EXT MCP HTTP/SSE (`HttpxMcpTransport:61`,
  `MockMcpTransport:43` in tests) OUT candidates (`ToolCandidate:37`) ERR 502 PERM owner EDGE live verify
  (`test_live_mcp_verify.py`).
- **B61 evals datasets/runs** (`evals/:56-176` + `runner`/`worker`): WHAT offline quality WHY regression WHO owner
  PRE dataset items IN run config STATE eval_datasets/items/runs + results EXT provider calls via gateway OUT
  RunQueued→RunRead+Comparison (`:141`)+Failures (`:176`) ERR 404 RETRY worker retry PERM owner EDGE
  `test_evals_worker_p1.py` covers queue.
- **B62 benchmarks** (`benchmarks/:21-46`): WHAT timed runs WHY perf WHO owner STATE benchmark_runs EXT none OUT
  list ERR none PERM owner EDGE `test_benchmark_runs.py`.
- **B63 traces/spans** (`traces/:26,41` + `tracing/recorder.py:39`): WHAT span capture WHY debug WHO system PRE
  request STATE traces+spans (sanitized `sanitize_span:39` — no secrets) EXT none OUT TraceDetail ERR 404 PERM
  agent scope (`test_traces_agent_scope_p1.py`) EDGE inspector read path.
- **B64 prompts render/test/compare** (`prompts/:175-193` + agent-slots `:79`): WHAT template→text WHY reuse WHO
  user/agent PRE version exists IN vars; missing→422 STATE none (render pure) EXT none (test-render may call model)
  OUT RenderOut/TestOut/CompareOut ERR 422 PERM owner EDGE publish/rollback (`:148,:157`).

## F8 ANALYTICS / ADMIN / EXPORTS (8)

- **B65 analytics reads** (9+8 routes): WHAT summary/timeseries/breakdown/models/heatmap/performance/conversations/
  widgets/export + key-scoped twins WHY dashboards WHO user/admin PRE data present IN window params defaults 30d;
  bad→422 STATE read aggregates (+short-TTL Valkey `constants.py:13`) EXT none OUT schema pages ERR none PERM
  owner/admin EDGE consistency tests (`test_analytics_consistency.py`, `test_intelligence.py`).
- **B66 admin aggregates** (`admin/:70-196` 13 + `services/admin/*` 16): WHAT dashboard/keys/usage/models/providers/
  users/costs/tokens/cache/media/errors/health(+stream) WHY ops WHO platform admin PRE admin role STATE reads +
  `activity` counters EXT provider/cache probes OUT Admin* schemas (+SSE stream) ERR 403 PERM
  `platform_admin_required` EDGE `emit_event` audit (`main.py` access_log) never raises.
- **B67 compliance cases** (`incidents/:29-284` 22): WHAT vuln/complaint/legal-contact intake + triage + subprocessors
  WHY legal duty WHO public/admin PRE none for intake IN reports; spam→abuse path STATE 5 tables EXT none OUT
  CaseListPage ERR 404 PERM admin for triage EDGE `test_incidents_cases.py`, `test_governance_abuse.py`.
- **B68 governance policies/abuse** (`governance/:25-119` 11): WHAT provider-policies + abuse-reports/appeals WHY
  trust&safety WHO admin/user PRE policy exists STATE provider_policies+abuse_reports EXT none OUT reads ERR 404
  PERM mixed EDGE stale-policy view (`:35`).
- **B69 exports** (`exports/:18-80` 4 + `exporters.py`): WHAT conversation/analytics/history CSV WHY portability WHO
  user PRE data exists IN filters; huge→truncated flag (`X-Export-Truncated` header) STATE export_events rows EXT
  none OUT file + `Content-Disposition` ERR 404 PERM owner EDGE `test_exports.py`.
- **B70 request-log reads** (`request_logs/:18,41` + `totals:126`/`by_provider:151`): WHAT paged logs+summary WHY
  billing transparency WHO user PRE logs exist IN cursor pagination (`X-Next-Cursor`) STATE read EXT none OUT
  RequestLogPage ERR none PERM owner EDGE totals window math.
- **B71 security audit/kek** (`security/:17-56`): WHAT audit list + session revoke-all + KEK status WHY IR WHO admin
  PRE none STATE security_audit reads EXT KMS status OUT KEK fingerprint (never key) ERR 403 PERM admin EDGE GAP:
  thin tests.
- **B72 privacy/DSR/legal** (`privacy/:69-148` 10 + `legal/:15-54` 6): WHAT consents/retention/DSR/erasure + doc
  acceptances WHY GDPR WHO user/admin PRE identity verified IN DSR type; invalid→422 STATE 4+2 tables EXT none OUT
  DSRRead flows ERR 404/409 PERM self/admin EDGE erasure cascades to vectors+logs (`purge_audit`).

## F9 MODELS / CATALOG / REPOSITORY / PROVIDERS (9)

- **B73 provider CRUD** (`providers/:49-69`): WHAT BYOK rows WHY multi-provider WHO owner PRE org scope IN type+label
  unique STATE providers rows (creds encrypted) EXT none OUT ProviderRead ERR 409 dup PERM owner EDGE org twin
  (`orgs/providers/:21-93`).
- **B74 draft-validate/register/validate/discover** (`:74-119`): WHAT creds check + model list WHY safe onboarding
  WHO owner PRE creds present IN inline creds or ref STATE none persisted (validate) EXT provider APIs OUT
  DraftValidation/Validation/DiscoveryResult ERR 502 (`sanitize_validation_message`) RETRY none PERM owner EDGE
  discovered→`register:104` persists.
- **B75 security/reliability views** (`:124,:133`): WHAT per-provider posture WHY ops WHO owner PRE provider exists
  STATE reads (breaker describe `describe:247`) EXT probes OUT ProviderSecurity/ReliabilityRead ERR 404 PERM owner
  EDGE GAP: thin tests.
- **B76 model rows** (`models/:21-50` 5 + org twin): WHAT model registry WHY pinning WHO owner PRE provider exists
  STATE models rows EXT none OUT ModelRead ERR 404/409 PERM owner EDGE capability flags gate endpoints (B11).
- **B77 catalog** (`catalog/:20-50` 4): WHAT public provider/model catalog WHY discovery WHO anyone-authed PRE sync
  done STATE provider_catalog reads EXT none OUT pages+stats ERR none PERM authed EDGE template
  (`test_catalog_template.py`).
- **B78 repository sync** (`repository/:124-148` + `sync.py` + `scheduler.py`): WHAT pull vendor lists→canonical WHY
  fresh picker WHO scheduler/admin PRE sources configured IN manual sync trigger STATE sync_runs + rows EXT vendor
  APIs OUT SyncRunRead/history ERR partial→run marked degraded (never throws boot) RETRY scheduler backoff PERM
  admin EDGE TTL comfortably exceeds run (`constants.py:33`).
- **B79 canonical lookup/map** (`:77-130` + `lookup.py`/`mapping.py`/`canonical.py`): WHAT label→canonical+prices WHY
  stable pricing WHO pipeline PRE synced STATE canonical_model reads + Valkey (`repository_*` keys `:47-55`) EXT none
  OUT CanonicalDetail/pricing pin ERR 404→fallback estimator PERM internal EDGE pricing snapshot
  (`:261` internal).
- **B80 provider health validate** (`provider_health.py` + probe cache): WHAT live creds check WHY early failure WHO
  owner/system PRE creds STATE Valkey validation key (`keys.py:29`) EXT provider ping OUT valid+latency ERR 502
  scrubbed RETRY none PERM owner EDGE `test_provider_lifecycle.py`.
- **B81 embedding models registry** (`embedding_models/:36-93` 7): WHAT embd model rows WHY KB versioning WHO owner
  PRE sidecar reachable IN model_key; unknown→404 STATE embedding_models rows EXT embd `/v1/models` OUT
  EmbeddingModelRead/test (`:62`) ERR 502 PERM owner EDGE default (`:54`) used by ingest.

## F10 EMBD / OCR / LAYA SIDECARS (9)

- **B82 embd embeddings** (`embd router.py:153,169,188`): WHAT `POST /v1/embeddings|/v1/embed|/v1/embed-image` WHY
  vectors WHO backend (`INTERNAL_EMBED_TOKEN` `:58-78`) PRE model loaded (`/ready:109`) IN texts ≤max-batch
  (`EMBD_MAX_BATCH_SIZE:32`, 413 over) / bytes ≤cap (`_check_bytes:78`) STATE none (stateless) EXT HF weights vol
  OUT 384-d normalized vectors ERR 401/413/503-not-ready RETRY backend-side once PERM service EDGE
  `test_embd_exhaustive.py`, live `test_live_bge.py`.
- **B83 embd admin** (`:203-219` 4 + `:141-147` status/models): WHAT download/switch/benchmark WHY model ops WHO
  backend-admin PRE token IN model id allow-listed (`EMBD_ALLOWED_MODELS`) STATE manager switch EXT HF OUT
  status ERR 403/502 PERM service EDGE `test_model_agnostic.py` multi-model hub.
- **B84 embd health surface** (`:87-132` 6): WHAT liveness vs readiness split WHY safe probes WHO kube/compose PRE
  none STATE loaded flag + last-validate ts EXT none OUT 200/503 ERR none PERM none/open for /health,/ready EDGE
  probe does NO inference.
- **B85 ocr extract** (`ocr router.py:49`): WHAT `POST /v1/extract` WHY scanned docs WHO backend
  (`INTERNAL_OCR_TOKEN` `:28-47`) PRE warmup ok (`/ready:101` 503 until `OCR_CAPABILITY_CONFIRMED`) IN image/pdf
  bytes; empty→422 STATE none EXT PaddleOCR PP-OCRv5 CPU OUT text+boxes+conf ERR 401/422/503 RETRY backend routing
  fallback (`ocr/routing.py`) PERM service EDGE `test_ocr_p05_live.py` p05 gate, `test_local_ocr.py`.
- **B86 ocr models/health** (`:82,:90-133`): WHAT list models + health/ready WHY ops STATE none EXT none OUT lists
  ERR none PERM mixed EDGE prepull script (`scripts/prepull_models.py`) warms vol.
- **B87 laya evaluate** (`laya/app.py:101`): WHAT `POST /evaluate` MoE categories WHY guardrail signal WHO backend
  PRE router loaded (`engine.startup:82`, preload `:99-106`) IN text+categories; empty→422 STATE none EXT none
  (local torch) OUT RawResult scores ERR 503-not-loaded RETRY none PERM service EDGE device resolve
  (`engine._resolve_device:46`), `MODEL_VERSION` pin.
- **B88 laya health/version** (`:71,:91` + `config.py:31`): WHAT version + ready WHY rollout safety STATE loaded flag
  EXT none OUT version string ERR 503 PERM open EDGE eval harness (`eval/sweep.py`, `EVAL_REPORT.md`).
- **B89 embedding-service mgmt** (`embedding_service/:26-79` 7): WHAT backend façade over embd admin WHY single pane
  WHO admin PRE sidecar reachable STATE plan rows (ServicePlan) EXT embd admin OUT status/switch/download/benchmark
  ERR 502 passthrough RETRY none PERM admin EDGE `test_embedding_service_mgmt.py`.
- **B90 kb↔sidecar orchestration** (`ingestion:172-208`, `embeddings/client.py`, `ocr/client.py`): WHAT route
  extract→ocr, chunk→embd WHY correct modality WHO pipeline PRE sidecars ready STATE job rows EXT both sidecars
  OUT vectors+text ERR sidecar 503→job retry w/ backoff / RAG degrades to keyword RETRY bounded PERM system EDGE
  timeouts (`test_kb_timeouts.py`, `test_live_*`).

## F11 RELIABILITY / OUTBOX / SCHEDULERS (8)

- **B91 breaker** (`breaker.py:167-307` + Rust `breaker.rs:99-240`): WHAT per-provider circuits WHY fast-fail WHO
  pipeline PRE failures counted IN threshold 5 / open 30s / attempts 3 / backoff 0.2→2.0s (Rust `:14-18`; Py
  `:114-135`) STATE in-process counters EXT none OUT allow/deny ERR open→503/ModelUnavailable RETRY half-open
  probe PERM n/a EDGE parity differential tests.
- **B92 idempotent jobs** (`kb IdempotentJobStore:444`, `run_by_key:127`, `args_hash:143`): WHAT dup-suppression WHY
  at-least-once callers WHO services PRE key present STATE job/claim rows+keys EXT none OUT same handle ERR none
  PERM scope EDGE TTL-bounded.
- **B93 outbox relay** (`relay_batch:46`, `relay_forever:90`): WHAT async drain to ledger WHY no request-path DB
  coupling WHO background PRE rows pending STATE outbox_events→ledger EXT S4 HTTP (Stage-1 direct) OUT delivered
  ERR poison→parked+alert (`_client_down:137`) RETRY infinite backoff PERM service EDGE `s1_outbox/test_outbox.py`.
- **B94 schedulers** (`jobs/scheduler.py`, `repository/scheduler.py`, promptlog `queue.start`): WHAT retention/
  reconcile/sync ticks WHY hygiene WHO lifespan PRE started once STATE purges (holds terminal `:171`, events
  `:233`) EXT none OUT metrics ERR isolated (never breaks boot) PERM system EDGE shutdown drains
  (`shutdown_tasks:442` 10s `main.py` shutdown).
- **B95 stale sweep** (`sweep_stale_running:1030` ×3 apps): WHAT RUNNING→FAILED on boot WHY tasks are gone WHO
  lifespan PRE rows stuck STATE updates EXT none OUT count ERR none PERM system EDGE reason strings per app.
- **B96 SSE resume** (`stream/:102`, `subscribe:404`, `current_buffer:417`): WHAT poll missed chunks WHY reconnects
  WHO user PRE generation exists STATE Valkey buffer EXT none OUT buffered events ERR 404 PERM owner EDGE
  `X-Accel-Buffering: no` (`public_gateway/router.py:33`).
- **B97 cache-purge/invalidate** (`cache_invalidate_sync:337`, `search._invalidate:26`, key `invalidate:154`):
  WHAT coherence WHY stale reads WHO writers PRE mutation STATE deletes by pattern (`section_pattern:16`) EXT none
  OUT count ERR best-effort PERM writer EDGE tombstones beat cache (B27).
- **B98 live probes** (compose healthchecks + `/health/*` ×3 apps + Rust 2): WHAT liveness vs readiness WHY
  orchestrator truth WHO compose/kube PRE deps STATE SELECT 1 / Valkey ping / loaded flags EXT dep probes OUT
  200/503 ERR degraded 503 (backend stays up) PERM open EDGE qdrant NONE-check by design (fails closed).

## F12 ORG ANALYTICS / SETTINGS / MISC (8)

- **B99 org overview/search** (`overview/:22-41` 4): WHAT org cards+permissions catalog WHY switcher UI WHO member PRE
  membership STATE reads EXT none OUT OrgCard/OrgRead ERR 404 PERM member EDGE search scoped to member orgs.
- **B100 org analytics** (`analytics/:18-30` 2 + `services/analytics/*`): WHAT org+member usage WHY chargeback WHO
  manager PRE data STATE aggregates EXT none OUT Overview/MemberAnalytics ERR none PERM manager EDGE GAP: thin.
- **B101 requests join-flow** (`requests/:17-42` 4): WHAT ask-to-join + approve/reject WHY gated orgs WHO user/admin
  STATE invitation-as-request rows EXT none OUT Invitation/MemberRead ERR 409 dup PERM admin-approve EDGE distinct
  from invites (B29).
- **B102 permissions sets** (`permissions/:23-61` 6 + teams `:78`): WHAT reusable sets + clone + assign WHY RBAC WHO
  admin PRE set exists STATE 5 mapping tables EXT none OUT sets+member views ERR 404/409 PERM admin EDGE team-set
  vs member-set merge in `guards.py`.
- **B103 settings** (`settings/:29-123` 9): WHAT prefs/profile/password/sessions/delete-request WHY account WHO user
  PRE verified for sensitive (`require_fresh_confirmation:118`) STATE users+sessions EXT none OUT reads ERR 403
  stale-auth PERM self EDGE sessions list+revoke (`:93,:102,:113`).
- **B104 shares public** (`shares/:65` public token): WHAT link-shared conversation WHY collaboration WHO link holder
  PRE share active IN token; revoked→404 STATE read (no auth) EXT none OUT PublicShareRead ERR 404 PERM link EDGE
  regenerate rotates token (`:56`).
- **B105 legal acceptances** (`legal/:37-54`): WHAT doc accept + reaccept-required WHY ToS updates WHO user PRE doc
  version STATE acceptances rows EXT none OUT lists ERR 409 dup PERM self EDGE age-gate interplay (B3).
- **B106 scores** (`scores/:17-49` 3): WHAT user ratings WHY feedback WHO user PRE message exists STATE scores rows
  EXT none OUT ScoreRead/List ERR 404 PERM owner EDGE GAP: no tests, no consumer wired (dead-end?).

## F13 RUST GATEWAY PARITY (12)

Each mirrors a Python behavior; differential tests lock parity.

- **B107 openai chat** (`routes.rs openai_chat` ← `translate.from_openai_chat:268`): WHAT `POST /v1/chat/completions`
  WHY Rust fast path WHO key PRE limits pass IN OpenAI schema; bad→422 STATE spend+ledger EXT S2/provider OUT
  OpenAI payload or SSE ERR mapped AppError RETRY pre-bytes PERM key EDGE `sse_formats.rs` byte checks.
- **B108 responses** (`responses_chat` ← `from_responses:363`): WHAT `POST /v1/responses` STATE same as B107 EDGE
  reasoning fields preserved.
- **B109 anthropic** (`anthropic_chat` ← `from_anthropic_messages:541`): WHAT `POST /v1/messages` EDGE tool-use
  shape parity (`test_anthropic_tool_streaming.py` Py side).
- **B110 internal chat** (`internal_chat` → `/api/v1/gateway/chat`): WHAT trusted in-cluster entry WHY frontend path
  WHO service PRE service JWT (`service_auth.rs:30`) STATE same pipeline minus key-auth EXT same OUT same ERR same
  PERM service EDGE no images/videos (→`not_implemented`, `:1204-1206`).
- **B111 media refusal** (`:1204-1206`): WHAT 501 for images/videos WHY unported STATE none OUT 501 ERR 501 PERM key
  EDGE Py remains the media path.
- **B112 pre/post audit** (`:901`, `:1113`): WHAT guardrail hooks in Rust WHY policy parity STATE triggers via S4 seam
  EXT S4 guardrail-eval OUT action ERR fail-closed PERM system EDGE `guardrail_post` recorded never downgraded
  (`:598` comment).
- **B113 spend/ledger** (`:642`, `:629` + `limits.record_usage:642`): WHAT micros buckets + ledger append STATE Valkey
  + S4 ledger EXT S3 spend snapshot/S4 ledger OUT ok ERR best-effort PERM service EDGE `SpendSource:55` local vs
  snapshot.
- **B114 deadline middleware** (`ctx.rs:104`): WHAT `x-deadline-ms` budget WHY SLO STATE none EXT none OUT 504 on
  breach ERR 504 PERM n/a EDGE `INTERNAL_SLO_MS:46` 50ms internal budget.
- **B115 idempotency compat** (`python_canonical:72`): WHAT Py-identical fingerprint WHY mixed-fleet safety STATE
  shared Valkey keys EXT none OUT same hashes ERR same PERM n/a EDGE `differential.rs` cross-checks.
- **B116 costing oracle** (`costing_oracle.rs:74`): WHAT property parity vs Py `calculate` STATE none OUT equal
  breakdowns ERR n/a EDGE `py_money_str:121` Decimal formatting parity.
- **B117 SSE bytes** (`sse.rs:872`, tests 45+110L): WHAT byte-exact framing WHY proxy compatibility STATE none OUT
  identical bytes ERR interrupted event shape fixed (`breaker.rs:240`) EDGE terminal-chunk convention.
- **B118 service tokens** (`service_auth.rs:15,30` + `split_service_identity:320`): WHAT S2↔S3 JWT WHY zero-trust
  mesh STATE none EXT none OUT claims ERR 401/403 PERM service EDGE `StubS2:263` vs `ReqwestS2:312` in tests.

## F14 CROSS-CUTTING / EDGE MATRIX (14)

- **B119 Unicode/i18n**: WHAT non-Latin inputs WHY global users STATE stored verbatim EXT provider-dependent OUT same
  ERR never 500 on encoding (422 only on schema) EDGE PII scanners language-limited (documented gap).
- **B120 giant payloads**: WHAT >limits bodies WHY DoS STATE rejected pre-DB EXT none OUT 413 ERR 413 PERM n/a EDGE
  `_check_bytes` (embd `:78`), `validate_file` (ingest `:85`), `max_doc_bytes:59`.
- **B121 clock skew**: WHAT TTL/window edges WHY distributed STATE Valkey TTLs authoritative EXT none OUT eventual
  consistency ERR none EDGE `_seconds_until_utc_day_end` (`limits.py:162`).
- **B122 concurrent spend**: WHAT two requests, one budget WHY races STATE micros INCR atomic EXT none OUT one wins
  429 ERR 429 loser PERM n/a EDGE reservation key serializes (`limits.rs:99`).
- **B123 provider outage**: WHAT 5xx/timeout WHY resilience STATE breaker opens after 5 (`breaker.rs:14`) EXT none OUT
  502/503 ERR mapped RETRY pre-bytes ×3 backoff RECOVERY 30s half-open PERM n/a EDGE validation cache keeps UX.
- **B124 Valkey outage**: WHAT cache down WHY degraded mode STATE bypass (S2 probe explicit; gateway caching tolerant)
  EXT none OUT slower but correct ERR never 500 for cache (`call_sync default:274`) EDGE spend enforcement falls back
  to Postgres (`postgres_spend:139`, Rust `SpendSource`).
- **B125 DB outage**: WHAT postgres down WHY survival STATE `/health/ready` 503; writes fail 503 (`ServiceUnavailable`)
  EXT none OUT 503 ERR 503 PERM n/a EDGE reads that can serve from Valkey still serve.
- **B126 Qdrant down**: WHAT vectors unavailable WHY RAG optional STATE fail-closed retrieval (empty context) EXT none
  OUT chat proceeds ungrounded ERR none (logged) PERM n/a EDGE `healthcheck: NONE` by design (compose).
- **B127 sidecar down**: WHAT embd/ocr/laya unreachable WHY graceful STATE ingest jobs retry; guardrail evaluator
  skipped; RAG keyword-fallback EXT none OUT degraded ERR 502 only when blocking (extract/test) PERM n/a EDGE laya
  never blocks chat (deterministic still enforced).
- **B128 secret rotation**: WHAT KEK/credential change WHY hygiene STATE versions rows; tombstones invalidate cache
  EXT none OUT seamless ERR decrypt-fail→502 PERM admin EDGE `test_audit_*` isolation suites.
- **B129 tenant isolation**: WHAT cross-org access WHY security STATE org-scoped queries everywhere EXT none OUT 404
  (not 403, anti-enumeration) ERR 404 PERM membership EDGE `test_scope_isolation.py`, `test_audit_isolation.py`.
- **B130 email-verification gating**: WHAT unverified blocked WHY spam STATE flag EXT none OUT 403
  `EmailVerificationRequiredError:114` ERR 403 PERM verified EDGE `test_email_verification.py`.
- **B131 account deletion**: WHAT soft-delete→purge WHY GDPR STATE deleted_at + purge audit EXT none OUT 403 interim
  (`:121`) ERR 403 PERM self EDGE `test_account_deletion.py`.
- **B132 frontend cutover**: WHAT gateway-py/platform-py reuse ports WHY zero-URL-change deploys STATE none (config)
  EXT none OUT same surface ERR n/a PERM ops EDGE orchestrator stops monolith before starting platform-py (compose
  comments) — port-collision trap documented, no test.

Total behaviors: 8+12+6+10+8+10+10+8+9+9+8+8+12+14 = **132**.
