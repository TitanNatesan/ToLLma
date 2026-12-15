# Rust vs Python Assessment

> Per-candidate verdicts against the 12-dimension framework. Evidence first, verdict second.
> Scale: **Rust preferred / Python preferred / Either / Hybrid / Remain**.
> Confidence: High (measured or multi-file evidence) / Medium (single-source or inferred) / Low (needs probing).

## 1. Edge ingress + session/public auth + SSE framing (part of Gateway)

| Criterion | Finding |
|---|---|
| Runtime/concurrency | I/O-bound, 1000s of concurrent SSE connections; Python `asyncio` handles this today (`stream_events`, `GenerationManager.spawn`). No CPU bottleneck evidenced. |
| Streaming | SSE framing is trivial in both; backpressure/cancellation semantics are the hard part and live in app code, not the framework. |
| Ecosystem | Axum + Tokio is the mature choice (tower timeouts/rate-limit, `tokio::select!` for cancel). Auth (JWT/cookie/session) is commodity in both. |
| Reliability | Rust's type system eliminates the class of bugs this path fears most: dropped reservations, double-settle, unauthed bypass on refactor. |
| Ops | One more binary + contract to version; SSE contract tests must be cross-language. |

**Verdict: Rust preferred (as part of the Gateway service, not standalone). Confidence: High.**
Reason: the ingress path is a thin, hot, high-concurrency policy shell with almost no AI-ecosystem touchpoints; Rust buys memory-per-connection and compile-time enforcement of money/security paths.

## 2. Provider execution (adapters + factory + dispatch)

| Criterion | Finding |
|---|---|
| Ecosystem | Decisive Python advantage *as implemented*: 5 hand-rolled `httpx` SSE parsers with 10+ contract tests each (`test_openai_*`, `test_anthropic_*`, `test_bedrock*`, `test_caching_gemini`), Bedrock SigV4 via `boto3`, Vertex auth via `google-auth`. No Rust SDK needed (raw HTTP ports cleanly), but every wire quirk (`reasoning_content` vs `reasoning_details`, `input_json_delta`, inference-profile retry, `<think>` wrapping) would need re-discovery and re-testing in Rust. |
| Concurrency | I/O-bound (upstream latency dominates); Python `asyncio` + `httpx` connection pooling is sufficient. No measured bottleneck. |
| Reliability | Rust would harden timeout/cancel discipline, but `breaker.guarded_call` + per-family timeouts already encode it. |
| Velocity | Rewriting 5 adapters + translators + usage extraction is the single largest porting cost in the codebase. |

**Verdict: Python preferred (keep `services/gateway/adapters/*` + `factory` + `dispatch` + `translators` in Python). Confidence: High.**
Reason: ecosystem + tested-behavior preservation outweigh theoretical throughput. Rust port is possible (all raw HTTP except boto3/google-auth auth helpers) — sequence it only if the Python runtime becomes the measured bottleneck. Bedrock/Vertex auth helpers are the two genuine SDK dependencies; both have Rust equivalents (`aws-sdk-bedrockruntime`, `google-auth` via `jsonwebtoken`+`reqwest`) if ever ported.

## 3. Usage metering + cost math (`costing.py`, `limits.py`, `key_policy.py`, ledgers)

| Criterion | Finding |
|---|---|
| Correctness | Pure function (`calculate`) + reservation/reconcile protocol + dual ledgers; the risk is semantic (double-count, lost reservation), not computational. Rust's ownership model maps well to reservation handles; Python's current discipline relies on `never raises` + savepoints. |
| Precision | `Decimal` per-1M math; Rust `rust_decimal` is equivalent. Transactional consistency needs PG, not language. |
| Scaling | Reservation writes are Valkey-bound; language-independent. |

**Verdict: Hybrid — math + reservation protocol in Rust (Gateway), durable ledger writes stay beside the API that owns them, reconciliation job in Python initially. Confidence: Medium.**
Reason: metering must live on the request path (fail-closed budgets), so it follows the Gateway language; the rollup/analytics side stays Python where the engines already are. The critical decision is transactional (outbox pattern, Document 5), not linguistic.

## 4. Platform / control plane (auth, orgs, keys, providers mgmt, admin, budgets, compliance)

| Criterion | Finding |
|---|---|
| Workload | CRUD-heavy, I/O-bound (PG + Valkey), low CPU, modest concurrency. 683-test suite guards behavior. |
| Ecosystem | SQLAlchemy 2.x patterns, Fernet, Argon2, PyJWT, SMTP — all commodity in Rust (`sqlx`, `argon2`, `jsonwebtoken`, `lettre`) but a full rewrite for no runtime gain. |
| Velocity | Largest file count (~150 files across orgs/keys/privacy/legal/governance/incidents); porting cost dwarfs any memory saving. |

**Verdict: Remain in Python (monolith core, or first extraction as a Python service). Confidence: High.**
Reason: no performance or ecosystem pressure; rewrite cost with zero user-visible gain. Revisit only if memory footprint of the control plane alone justifies it (measure first: `docker stats` RSS vs traffic).

## 5. Model intelligence (sources/sync/lookup/mapping/scheduler)

| Criterion | Finding |
|---|---|
| Workload | Batch fetch (1 HTTP call per 6h), CPU-trivial normalize/merge, PG upserts. Scheduler is one APScheduler job. |
| Ecosystem | `httpx` + defensive per-record parsing; `models.dev` is plain JSON — no SDK. Either language is trivially capable. |
| Isolation | The real argument is failure isolation (catalog fetch must never impact request path), not language. |

**Verdict: Either (recommend Python first: move as-is behind an internal API). Confidence: High.**
Reason: no force favors Rust; keeping Python preserves the payload-injectable test design and the fail-closed merge semantics verbatim. Rust rewrite is cheap later if desired (pure JSON→PG batch).

## 6. Conversations / workspace (conversations, messages, attachments, shares, search, exports)

| Criterion | Finding |
|---|---|
| Workload | PG-heavy tree queries, FTS, Valkey 300s caches; SSE reattach reads. I/O-bound. |
| Coupling | Deepest coupling in the monolith: gateway writes messages, compaction calls gateway summarizer, search index invalidation on every write. A language split here pays the serialization tax on the hottest internal seam. |

**Verdict: Remain in Python with the gateway-adjacent services (do not split by language). Confidence: High.**
Reason: the seam is active (writes + reads both directions per request); splitting it across languages buys nothing and complicates the exactly-once ledger.

## 7. KB / retrieval / memory / agents / tools (intelligence cluster)

| Criterion | Finding |
|---|---|
| Ecosystem | Python-favored where it matters: `httpx`-REST Qdrant client (custom, portable), `pypdf`/`pypdfium2`/`pillow` raster pipeline, SMTP, MCP over HTTP. No LangGraph (custom loop) — so no framework lock-in, but also no Rust agent framework to migrate *to*; `services/agents/executor.py` semantics (caps, grants, approvals, `recover_run`) would need a faithful Rust reimplementation with zero ecosystem help. |
| Concurrency | Agent runs are synchronous in-request today — the scaling fix is a durable queue + worker (language-independent), not a rewrite. Retrieval is Qdrant/embd-bound. |
| Reliability | Durable execution (lease, heartbeat, resume) matters more than language. |

**Verdict: Python preferred (keep cluster in Python; add queue + worker before any language debate). Confidence: High.**
Reason: the binding constraint is durability/scale-out architecture, solvable in Python with the existing engines; a Rust rewrite re-implements unproven semantics without ecosystem support.

## 8. Guardrail enforcement (hot path) vs evaluators (cold path)

| Criterion | Finding |
|---|---|
| Hot path (`enforcement.py`, `resolution.py`, deterministic engine) | Sync, microsecond-scale, per-request on both planes; in-process call today. Any network hop adds p99 latency to every LLM call. |
| Cold path (Laya HTTP, LLM evaluator, OpenAI moderation, JEV) | Already network calls; language-independent. |

**Verdict: Hybrid — deterministic enforcement + resolution as an in-process Rust library inside the Gateway (or Python module if Gateway stays Python); evaluators stay as they are (Laya service, Python LLM/moderation callers). Confidence: High.**
Reason: never turn a sub-millisecond policy check into a network call. If Gateway is Rust, enforcement compiles in; if Gateway stays Python, keep `enforcement.py` where it is. Either way: no new service for the hot path.

## 9. Background jobs (9 APScheduler jobs + prompt-log queue + eval worker)

| Criterion | Finding |
|---|---|
| Workload | Minutes-to-hours cadence, PG/Valkey-bound, per-item exception isolation. No CPU pressure. |

**Verdict: Remain (move each job to its owning service; keep APScheduler in Python). Confidence: High.**
Reason: no driver for Rust (`tokio-cron` vs APScheduler is a wash at this cadence); NATS/JetStream is unwarranted until a second consumer for any event exists.

## 10. Sidecars (embd, ocr, laya)

Already independent Python/FastAPI services with HTTP contracts, token/no-auth schemes, and health/ready probes. No language question is asked by the audit brief, and none is warranted: embd is `sentence-transformers`-bound (Python-native ecosystem), ocr is PaddleOCR-bound, laya is a checkpoint-inference service. **Verdict: Remain (all three). Confidence: High.**

## Summary table

| Candidate | Verdict | Confidence | One-line reason |
|---|---|---|---|
| Gateway ingress + metering + deterministic guardrails | Rust preferred | High | Hot, concurrent, money/security-critical, no AI-ecosystem touch |
| Provider adapters + dispatch + translators | Python preferred | High | 5 tested wire protocols; port = largest cost, least gain |
| Control plane (auth/orgs/keys/admin/compliance) | Remain (Python) | High | CRUD, no pressure, huge port cost |
| Model intelligence | Either (Python first) | High | Batch JSON→PG; isolation > language |
| Workspace (conversations/knowledge-write) | Remain (Python) | High | Hottest internal seam; don't pay serialization tax |
| KB/agents/tools/memory | Python preferred | High | Durability (queue) first; no Rust agent ecosystem to move to |
| Hot guardrail enforcement | Hybrid (in-process lib) | High | Never network-hop a sub-ms policy check |
| Jobs/queue | Remain (APScheduler/Python) | High | Cadence too low for language to matter |
| embd / ocr / laya | Remain | High | Already services; ecosystem-bound to Python |
