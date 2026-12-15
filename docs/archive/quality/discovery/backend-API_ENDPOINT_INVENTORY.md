# BACKEND API ENDPOINT INVENTORY (453 endpoints, code-evidenced)

Conventions: Auth `JWT`=cookie/Bearer session (`core/dependencies.py:48-155`); `ADMIN`=
`platform_admin_required:155`; `KEY`=API key (`public_gateway/service.py:258`); `CHATKEY`=chat key
(`gateway/key_policy.py:93`); `SVC`=INTERNAL_SERVICE_TOKEN (`runtime_app/auth.py:26`)+service identity
(`:38`); `OPEN`=no auth; `LINK`=unguessable token. Codes: canonical envelope
(`core/exceptions.py:238-246`): 200/201/202/204/401/403/404/409/410/422/429/402/502/503/504.
Pagination: cursor via `X-Next-Cursor` response header (exposed CORS `platform_app/main.py`); page bodies
where noted. Rate limits: `core.rate_limit.limit` on auth; gateway spend buckets (`limits.py:94-167`).
Idempotency: `Idempotency-Key` header on POST /v1/* + run-by-key + job stores.
Timeouts: provider per-type (`breaker.py:114` Py / `breaker.rs:71` Rust); guardrail isolate 12s
(`enforcement.py:333`); S2 pre-bytes retry ×3 backoff 0.2→2.0s, NEVER post-bytes.

## A. PUBLIC GATEWAY `/v1` — `api/public_gateway/router.py:31` (Auth: KEY) — 8 endpoints

Full pipeline per call (traced §H): Client→(Rust or Py)Gateway→S3 Platform(key/budget/route)→S4
Workspace(model/resolve)→S2 Runtime/Provider→Usage→Costing→Ledger→promptlog.

| Method + URL (file:line) | Req schema / Headers | Codes | Side effects (DB/Cache/EXT) | Stream/Timeout/Retry/Idem |
|---|---|---|---|---|
| POST `/v1/chat/completions` (`router.py:218`) | OpenAI chat body; `Idempotency-Key?` | 200 SSE/JSON,401,402,403,404,409,422,429,502 | B9–B20 pipeline; hold→settle; ledger; promptlog | SSE `text/event-stream` + `X-Accel-Buffering:no` (`:33`); pre-bytes retry only; idem replay |
| POST `/v1/responses` (`:235`) | Responses API body | same | same + reasoning tokens priced | same |
| POST `/v1/messages` (`:252`) | Anthropic body | same | same via translators | same |
| GET `/v1/me` (`:271`) | — | 200,401 | `last_used` touch only | none |
| GET `/v1/models` (`:280`) | — | 200,401 | catalog read (Valkey cached) | none |
| POST `/v1/images/generations` (`:301`) | size/prompt | 200,401,402,422,502 | `actual_image_cost` (`cost_estimator.py:293`); media ledger | sync only; estimator pre-auth |
| POST `/v1/images/edits` (`:316`) | image+mask multipart | same + 413/422 file | attachment temp objects | same |
| POST `/v1/videos/generations` (`:331`) | prompt+size/duration | same | `estimate_video_cost` (`:348`) | async job; poll via generations API |

Rust mirror (`routes.rs:1200-1206`): `POST /v1/chat/completions`, `POST /v1/responses`,
`POST /v1/messages` (B107–B109), `POST /v1/images|videos → 501 not_implemented` (B111),
`GET /health/live:1198`, `GET /health/ready:1199`, `POST /api/v1/gateway/chat:1203` (B110).

## B. IN-APP GATEWAY `/api/v1/gateway` + `/api/v1/chat` — `api/gateway/router.py:25,29` (Auth: JWT/CHATKEY) — 8

| Method + URL | Codes / notes |
|---|---|
| GET `/api/v1/chat/keys` (`:32`) | 200 `list[ChatKeyRead]`; owner keys for app |
| GET `/api/v1/chat/models` (`:40`) | 200 `list[ModelRead]`; capability-filtered (B11) |
| POST `/api/v1/gateway/chat` (`:70`) | 200 `ChatResponse`; sync chat via GenerationManager (B21–B23) |
| POST `/api/v1/gateway/stream` (`:83`) | 200 SSE; subscribe+buffer (B22/B96) |
| GET `/api/v1/gateway/stream/{generation_id}` (`:102`) | 200 replay buffer; 404 |
| POST `/api/v1/gateway/generations/{id}/cancel` (`:113`) | 200 `GenerationCancelRead`; cooperative cancel (B22) |
| GET `/api/v1/gateway/generations/by-client/{client_key}` (`:120`) | 200 active or 404 |
| GET `/api/v1/gateway/generations/{generation_id}` (`:127`) | 200 `ActiveGenerationRead` |

## C. AUTH `/auth` — `api/auth/router.py:37` (OPEN→JWT) — 14

`POST /signup:65`(201;B1) `GET /verify:89`(B2) `POST /confirm-age:98`(B3) `POST /resend-verification:109`
`POST /login:120`(B4, lockout) `GET /google/login:132` `GET /google/callback:143`(B5) `POST /refresh:181`
`POST /logout:201` `GET /me:218` `POST /restore:223` `POST /forgot-password:242`(always-200)
`GET /reset-password/validate:252` `POST /reset-password:260`(B7). Headers: `Set-Cookie ACCESS_COOKIE`
httpOnly; 429 on `limit(scope=auth)`; schemas `AuthResponse/VerifyResponse/RefreshResponse/UserRead`.

## D. PROVIDERS+MODELS+CATALOG+REPO — 29

Providers `/api/v1/providers` (`router.py:28`, JWT): `POST :49`(201) `GET :54` `GET /{id}:59`
`PATCH /{id}:64` `DELETE /{id}:69`(204) `POST /draft-validate:74` `POST /register:104`(201)
`POST /{id}/validate:113` `POST /{id}/discover:119` `GET /{id}/security:124` `GET /{id}/reliability:133`(11; B73–B75).
Models `/api/v1/models` (`:14`, JWT): `POST :21`(201) `GET :26` `GET /{id}:39` `PATCH :45` `DELETE :50`(204) (5; B76).
Catalog `/api/v1/catalog` (`:17`, JWT): `GET /providers:20`(page) `GET /providers/{slug}:36`
`POST /providers/{slug}/connection-template:41` `GET /stats:50` (4; B77).
Repository `/api/v1/model-repository` (`:25`, JWT): `GET /stats:42` `GET /models:47`(page)
`GET /canonical:77`(page) `GET /canonical/{id}:98` `GET /models/{entry_id}:107` `GET /lookup:112`
`POST /sync:124` (triggers scheduler run) `POST /map:130` `GET /sync-history:148` (9; B78–B79).

## E. KEYS `/api/v1/keys` (`router.py:31`, JWT) — 13 + BUDGETS `/api/v1/budgets` (`:14`, JWT) — 6

Keys: `POST :65`(201 raw-once) `GET :74`(list) `GET /{id}:83` `PATCH :90` `DELETE :100`(204+tombstone)
`POST /{id}/rotate:107`(201) `PUT /{id}/policy:116` `PUT /{id}/ip-rules:127` `PUT /{id}/model-permissions:138`
`GET /{id}/analytics:149` `GET /{id}/routing:159` `PATCH /{id}/routing:168` `GET /{id}/routing/decisions:179`
(B27; 429 on rotate abuse; schemas `KeyCreated/KeyRead/RoutingConfigRead`).
Budgets: `POST /pools:17`(201) `GET /pools:24` `GET /pools/{id}:31` `PATCH :38` `DELETE :48`(204)
`GET /pools/{id}/events:55` (B31).

## F. CONVERSATIONS `/api/v1/conversations` (`:30`, JWT) — 15 + MESSAGES `/api/v1/messages` (`:24`) — 9

Conversations: `POST :33`(201) `GET :39`(cursor list) `GET /{id}:57` `PATCH :62` `DELETE :68`(204)
`PATCH /{id}/pin:73` `GET /{id}/messages:79` `GET /{id}/usage:84` `GET /{id}/active-generation:89`
`GET /{id}/branches:98` `POST /{id}/branches:109`(201) `GET /{id}/tree:124` `GET /{id}/path:130`
`POST /{id}/compact:140`(202) `POST /{id}/select:152` (B21–B26).
Messages: `GET /{id}/history:27` `PATCH /{id}:36`(edit-branch→new version) `GET /{id}/generations:68`
`POST /{id}/regenerate:78`(202) `POST /{id}/generations/{run}/activate:99` `DELETE /{id}:112`(204)
`GET /{id}:121` `GET /{id}/siblings:132` `GET /{id}/children:142` (B24; 409 on concurrent regen).

## G. GUARDRAILS `/api/v1/guardrails` (`:28`, JWT/ADMIN) — 21

`GET :52`(list) `POST :59`(201) `GET /templates:65` `POST /from-template/{key}:72`(201)
`GET /health/laya:79`(sidecar probe) `POST /credentials/validate:86` `GET /effective:96`
`GET /triggers:109` `GET /triggers/{id}:132` `GET /{policy_id}:139` `PATCH :146` `DELETE :154`(204)
`POST /{id}/clone:161`(201) `POST /{id}/enable:168` `POST /{id}/disable:175` `POST /{id}/test:182`(dry-run)
`GET /{id}/evaluators:192` `POST /{id}/evaluators:200`(201) `PATCH /evaluators/{eid}:208`
`POST /evaluators/{eid}/revalidate:216` `DELETE /evaluators/{eid}:226`(204) (B37–B44).

## H. AGENTS `/api/v1/agents`+`/api/v1/secrets` (`:31,32`, JWT) — 17; RUNS — 10; TOOLS/MCP — 15

Agents: `POST :37`(201) `GET :45` `GET /{id}:59` `PATCH :68` `DELETE :77`(204) `POST /{id}/versions:87`
`GET /{id}/versions:97` `GET /{id}/versions/{n}:111` `POST /{id}/publish:122` `POST /{id}/rollback:132`
`POST /{id}/archive:142` `POST /{id}/grants:154`(201) `GET /{id}/grants:163` `DELETE /{id}/grants/{gid}:172`
`GET /{id}/runs:183` `GET /runs/{rid}:198` `GET /runs/{rid}/steps:207` (B55).
Runs (`agent_runs/router.py:32`): `POST /api/v1/agent-runs/test:44`(202 sandbox) `POST /v1/agents/{id}/invoke:62`(202,
idempotent B56) `GET /api/v1/agent-runs/{rid}:81` `GET .../steps:88` `GET .../events:96`(SSE)
`POST .../cancel:132` `POST .../approvals/{aid}/approve:139` `POST .../reject:148`
`GET .../{rid}/approvals:157` `GET .../approvals/{aid}:167` (B56–B58).
Tools (`tools/router.py:33,34`): `POST :39`(201) `GET :48` `GET /{id}:62` `PATCH :71` `DELETE :81`(204)
`POST /{id}/credential:89` `POST /{id}/test-invoke:99` `POST /approvals/{aid}/approve:108`
`POST .../reject:117`; MCP: `POST :128`(201) `GET :136` `GET /{sid}:150` `PATCH :159` `DELETE :168`(204)
`POST /{sid}/discover:176` (B59–B60; test-invoke 502-mapped).

## I. KB `/api/v1/kb` (`:31`, JWT) — 18; MEMORY — 6; PROMPTS — 17; PROMPT-LOGS — 9

KB: `POST :34`(201) `GET :42` `GET /jobs/{jid}:56` `GET /{id}:64` `PATCH :72` `DELETE :80`(204)
`GET /{id}/retrieval-config:88` `PATCH :97` `POST /{id}/documents:107`(201 multipart;413/422)
`GET /{id}/documents:144` `POST .../reindex:158`(202) `DELETE .../{doc}:167`(204)
`POST /{id}/embedding-migration:178`(202) `GET ...:187` `POST .../cutover:195` `POST .../rollback:204`
`POST .../retire:213` `POST /{id}/retrieve-test:221` (B45–B50).
Memory (`memory/:23`): `POST :26`(201) `GET :34` `POST /recall-preview:50` `GET /{fid}:63`
`POST /{fid}/correct:71`(201) `DELETE :80` (B51).
Prompts (`prompts/:31`): `POST :34`(201) `GET :42` `POST /associations:58`(201) `GET /associations:69`
`POST /agent-slots/render:79` `GET /{tid}:88` `PATCH :97` `DELETE :106`(204) `POST /{tid}/versions:114`(201)
`GET ...:123` `GET .../{n}:137` `POST .../publish:148` `POST .../rollback:157` `POST .../archive:166`
`POST .../render:175` `POST .../test:184` `POST .../compare:193` (B64).
Prompt-logs (`prompt_logging/:25`): `GET /settings:28` `PUT :35` `PUT /settings/keys/{kid}:42`
`GET /logs:50`(cursor) `GET /logs/export:88`(file) `GET /logs/{lid}:126` `DELETE :133`(204)
`POST /logs/purge:140` `GET /retention:149` (B32).

## J. EVALS — 11; BENCHMARKS — 3; TRACES — 2; SEARCH — 2; SCORES — 3; SHARES — 6; EXPORTS — 4; REQ-LOGS — 2

Evals (`evals/:29`): `POST /datasets:56`(201) `GET /datasets:65` `GET /datasets/{did}:77`
`POST .../items:88` `GET .../items:103` `POST .../runs:115`(202 queued) `GET .../runs:128`
`GET /runs/compare:141` `GET /runs/{rid}:153` `GET /runs/{rid}/results:163` `GET /runs/{rid}/failures:176` (B61).
Benchmarks (`:18`): `POST /runs:21`(201) `GET /runs:30` `DELETE /runs/{rid}:46`(204) (B62).
Traces (`traces/:15`): `GET :26`(page) `GET /{tid}:41` (B63; spans sanitized).
Search (`search/:15`): `GET :18`(q+filters) `GET /status:47` (B52; GAP tests).
Scores (`scores/:14`): `POST :17` `GET :27`(list) `DELETE /{sid}:49`(204) (B106; no consumer — candidate removal).
Shares (`shares/:14`): `POST :17`(201) `GET :26` `PATCH /{sid}:35` `DELETE :47` `POST /{sid}/regenerate:56`
`GET /public/{token}:65`(LINK, OPEN) (B104).
Exports (`exports/:15`): `POST /conversations:18`(202) `GET /conversations/{cid}:38`(file)
`GET /analytics:59`(file) `GET /history:80` (B69; truncation headers).
Request-logs (`request_logs/:15`): `GET :18`(cursor page) `GET /summary:41` (B70).

## K. ANALYTICS — 17; EMBEDDING — 14; ATTACHMENTS — 4

Analytics (`analytics/:27` 9): `GET /summary:40 /timeseries:49 /breakdown:59 /models:68 /heatmap:78
/performance:87 /conversations:96 /widgets:105 /export:115` (B65; short-TTL cache).
Analytics-api (`analytics_api/:18` 8): `GET /platform:31 /platform/export:40 /api-keys:57
/api-keys/{kid}:66 /api-keys/{kid}/timeseries:76 /network:87 /insights:97 /export:107` (key-scoped twin).
Embedding-models (`embedding_models/:22` 7): `POST :36`(201) `GET :45` `GET /default:54`
`POST /{key}/test:62` `GET /{id}:74` `PATCH :83` `DELETE :93`(204) (B81).
Embedding-service (`embedding_service/:22` 7, ADMIN): `GET /status:26` `PUT /config:34`
`POST /switch:43` `POST /download:52` `GET /models:61` `GET /downloads:71` `POST /benchmark:79` (B89; 502 passthrough).
Attachments (`attachments/:17`): `POST :20`(201 multipart) `GET /{aid}:62` `GET /{aid}/content:67`(bytes)
`DELETE :79`(204) (B-media; 413/422).

## L. SECURITY/GOVERNANCE/PRIVACY/LEGAL/ADMIN — 64

Security (`security/:14`, ADMIN): `GET /audit:17` `POST /sessions/revoke-all:45` `GET /kek/status:56` (B71).
Governance (`governance/:22`): `GET /provider-policies:25 /stale:35 POST :43(201) GET /{id}:52 PATCH :61
DELETE :71(204) POST /abuse-reports:80(201, OPEN) GET :89 GET /{rid}:99 PATCH /{rid}/status:108
POST /{rid}/appeal:119` (11; B68).
Privacy (`privacy/:19`): `GET /consents:69 PUT :77 GET /retention:86 PUT :95 POST /dsr:104(201)
GET /dsr:113 GET /dsr/{id}:121 PATCH :130 GET /export:140 POST /erasure:148` (10; B72).
Legal (`legal/:12`): `GET /documents:15 GET /documents/{slug}:21 POST /documents:27(ADMIN,201)
POST /acceptances:37 GET /acceptances/me:48 GET /reaccept-required:54` (6; B105).
Admin (`admin/:32`, ADMIN 13): `GET /dashboard:70 /api-keys:82 /usage:97 /models:106 /providers:117
/users:127 /costs:138 /tokens:148 /cache:158 /media:168 /errors:178 /health:188 /health/stream:196(SSE)` (B66).
Incidents (`incidents/:21` 22): public `POST .../vulnerability:29 /complaint:40 /legal-contact:51(OPEN)` +
`GET /subprocessors:62(OPEN)`; admin triage `GET/PATCH .../incidents:82-119, legal-requests:131-154,
vuln-reports:166-190, complaints:202-227, abuse-reviews:240, subprocessors:249-284(POST/PATCH/DELETE)` (B67).
Settings (`settings/:26` 9): `GET /preferences:29 PATCH :36 PATCH /profile:45 POST /password:61
POST /password/set:77 GET /sessions:93 DELETE /sessions/{sid}:102 POST /sessions/revoke-others:113
POST /account/delete-request:123` (B103; fresh-auth gate).
Notifications (`notifications/:14` 4): `GET :17 GET /unread-count:22 POST /{nid}/read:27 POST /read-all:33`
(B36; GAP tests).

## M. ORGS `/api/v1/orgs` (`router.py:29` + 10 sub-routers, JWT) — 60

Root: `POST :32`(201) `GET :40`(list). Overview (`overview/:18`): `GET /permissions/catalog:22`
`GET /search:28` `GET /{oid}:35` `PATCH :41`. Members (`members/:14`): `GET /{oid}/members:17`
`POST .../suspend:26` `POST .../resume:33` `DELETE ...:40`(204) `POST /{oid}/leave:47`(204).
Teams (`teams/:21`): `POST /{oid}/teams:24`(201) `GET :32` `GET .../{tid}:43` `PATCH :50`
`DELETE :57`(204) `POST .../members:64` `DELETE .../members/{uid}:71`(204) `PUT .../sets:78`.
Invitations (`invitations/:24`): `GET /invitations/mine:27` `GET /invitations/preview/{token}:33(OPEN)`
`POST /{oid}/invitations:41`(201) `GET :48` `DELETE ...:59`(204) `POST .../resend:66`
`POST /invitations/by-token/{t}/accept:73` `POST .../reject:80`(204) `POST .../accept-new:87`
`POST .../reject-new:109`. Keys (`keys/:15`): `POST /{oid}/keys:18`(201) `GET :32`
`DELETE ...:41`(204) `PATCH :47` `PUT .../policy:57` `PUT .../ip-rules:65` `PUT .../model-permissions:73`
`POST .../rotate:82`(201). Providers (`providers/:18`): `POST /{oid}/providers:21`(201)
`POST .../register:29`(201) `GET :37` `GET .../{pid}/models:43` `GET /{oid}/models:52`
`PATCH ...:60` `DELETE ...:68`(204) `POST .../{pid}/models:74`(201) `PATCH /{oid}/models/{mid}:84`
`DELETE ...:93`(204). Budgets (`budgets/:14`): `GET /{oid}/budget:17` `PATCH :24`.
Analytics (`analytics/:15`): `GET /{oid}/analytics/overview:18` `GET /{oid}/members/{uid}/analytics:30`.
Audit (`audit/:14`): `GET /{oid}/audit:17`(ADMIN). Permissions (`permissions/:20`):
`GET /{oid}/sets:23` `POST :31`(201) `PATCH ...:39` `DELETE ...:47`(204) `POST .../clone:54`(201)
`POST .../members/{uid}/sets:61`. Requests (`requests/:14`): `POST /{oid}/requests:17`(201)
`GET :24` `POST .../approve:35` `POST .../reject:42`(204). (B28–B30, B99–B102.)

## N. HEALTH — 3 (OPEN)

`GET /health:16` (liveness) `GET /health/ready:21` (SELECT 1 → 200/503) `GET /health/cache:44`
(`health/router.py:13`; compose healthcheck target; Rust twins `routes.rs:1198-1199`).

## O. INTERNAL SEAMS `/internal/v1` (SVC, same-process Stage-1) — 14

`GET /key-context:127` + `POST /key-context:150` (`keys/internal.py:45`) — S3 auth for gateway;
`POST /credential-mint:290` — short-lived S2 credential.
`GET /spend-snapshot:90` + `POST /budget-reserve:113`(201) `POST /budget-settle:151`
`POST /budget-refund:187` (`budgets/internal.py:33`) — S3 budget ops.
`GET /provider-entry:33` (`providers/internal.py:23`) — S3 provider row for S2.
`GET /model-entry:211` + `POST /model-entry:232` + `GET /pricing-snapshot:261`
(`repository/internal.py:36`) — S4 resolution for gateway.
`POST /ledger-append:360` (`request_logs/internal.py:54`) — S4 ledger for gateway/Rust `:629`.
`POST /guardrail-eval:154` (`evals/internal.py:39`) — S4 eval for Rust pre/post (`:901,:1113`).
`POST /summarize:83` (`conversations/internal.py:34`) — S4 compaction for gateway.
All require `INTERNAL_SERVICE_TOKEN` + `service_identity` allow-list; 50ms SLO (`live.rs:46`);
failure → caller fail-closed (gateway 503/502, never silent).

## P. S2 RUNTIME (SVC) — 4

`POST /internal/v1/invoke` (`invoke.py:44`) — streaming SSE verbatim / non-stream JSON (§B16);
`POST /internal/v1/probe` (`probe.py:61`) — validate+discover, 502-invalid, Valkey-cached;
`GET /health/live`, `GET /health/ready` (`main.py:60-79`) — OPEN, Valkey-bypass tolerant.
Schemas: `UnifiedProviderRequest/ProviderResponseBody/ProbeRequest/ProbeResponse`
(`runtime_app/schemas.py:1-142`).

## Q. SIDECARS — 21

embd (`embd/src/embd/api/router.py`, SVC except health): `GET /health:87 /v1/health:100 /ready:109
/v1/ready:132 /v1/status:141 /v1/models:146 /v1/max-batch:224(OPEN?)` + `POST /v1/embeddings:153
/v1/embed:169 /v1/embed-image:188 /v1/admin/download:203 /v1/admin/switch:213 /v1/admin/benchmark:218`
`GET /v1/admin/downloads:208` (12; B82–B84; `require_internal_token:58`).
ocr (`ocr/src/ocr/api/router.py`): `POST /v1/extract:49` + `GET /v1/models:82 /health:90 /v1/health:95
/ready:101 /v1/ready:132` (6; B85–B86).
laya (`laya/app.py`): `GET /health:71 /ready:91` + `POST /evaluate:101` (3; B87–B88).

## R. FULL CALL-PATH TRACES

**R1 OpenAI chat (Python monolith).**
`Client POST /v1/chat/completions (Bearer key, Idempotency-Key?)`
→ `public_gateway/router.py:218 chat_completions` → `service.api_key_required:258` [Valkey ctx|tombstone|DB
`keys.authenticate:375`; `touch_key_last_used`] → `policy_client_ip:133` → `_ip_allowed:220` → model resolve
(`factory.resolve_endpoint:64` + `model_resolution`) → `_require_capability:514` → routing `select:82` +
`_audit_route:427` → `_estimated_cost:303` → `check_pools:139` → `_prepare:586` (Valkey reserve) →
idempotency `begin:125` (409→replay / wait 30s→proceed) → guardrail-pre `:780` (laya+moderation, 12s) →
`dispatch.call_endpoint:19` [breaker `allow:185`; `run_with_retry:135`; adapter `chat:212`] → provider HTTPS
(egress proxy) → `_finalize_usage:330` (`calculate:82`) → `_record_usage:445` + settle (`holds.settle:102`)
+ `_log_request:370` → outbox `append_best_effort:75` → promptlog queue → `execute_unified:1120` returns
SSE (`_stream:49`) or JSON (`_chat_completion_payload:83`).
**R2 Same via Rust gateway.** Client→`routes.rs openai_chat`→`translate.from_openai_chat:268`→
`limits.check_request:587`[Valkey; `SpendSource`]→`idempotency.begin:153`→`guardrail_pre`(S4 seam)→
`s2/ReqwestS2:312`→S2`invoke`→provider→`costing.calculate:51`→`limits.record_usage:642`→S4`ledger-append:629`
→SSE (`sse.rs`) with terminal convention; failure mid-stream→`interrupted_envelope:240`, no retry (BUG-6 `:1022`).
**R3 In-app chat.** `POST /api/v1/gateway/chat`→`gateway/router.py:70`→`chat_key_context:93`→
`enforce_chat_policy:219`→`manager.spawn:432`→`_run:460` (same adapters/breaker/costing; `DbPersistPort:210`)→
SSE poll `/stream/{id}`; cancel→flag→`_finish_cancelled:579`; restart→sweep→FAILED.
**R4 KB ingest.** `POST /kb/{id}/documents`→`validate_file:85`→`ingest_document:370`→(pdf? ocr sidecar
`POST /v1/extract`: router) extract→`chunking`→embd `POST /v1/embed`→`qdrant_store` upsert+`kb_chunk_embeddings`
rows→job COMPLETE; failures retry via `IdempotentJobStore:444`.
**R5 Agent run.** `POST /v1/agents/{id}/invoke`→grants check→`create_run:189`(idempotent `:127`)→`run_loop:653`→
`build_gateway_model_call:452` (reuses R1 from `_prepare` onward with agent key ctx)→tool calls via
`registry.invoke:252` (approval park `:532`)→steps persisted→terminal run.
**R6 Evals/benchmarks.** `POST .../runs`→row QUEUED→`worker` picks→gateway calls per item→`metrics`→results rows;
failures→`FailureAnalysisRead`.

Endpoint totals: Python 418+8+14+2+2=**444**; Rust **9**; grand total **453**.
