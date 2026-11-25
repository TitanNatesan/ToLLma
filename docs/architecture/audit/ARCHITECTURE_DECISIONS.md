# Architecture Decisions

> ADR-style register. Status: PROPOSED (Phase 0 must resolve 01–08 before implementation).
> Evidence pointers are `path:line`-style where verified.

## ADR-01 — Adopt Proposal B (Hybrid polyglot), not A or C

- Context: V2 direction asks Rust+Python; the audit had to choose where each language earns its place.
- Options: (A) Rust-first incl. adapters; (B) Rust edge + Python runtime/platform; (C) Python-only split.
- Decision: B. S1 Gateway in Rust (Axum/Tokio); S2/S3/S4 in Python (moved code); sidecars unchanged.
- Reasoning: edge is hot/concurrent/money-critical with no AI-ecosystem touch (Document 3 §1); adapters are 5 tested wire protocols whose port is the largest cost for least gain (Document 3 §2); C solves nothing at the edge.
- Consequences: cross-language contracts required; team operates two toolchains on the request path.
- Rejected: A (regression risk + permanent ecosystem tax); C (edge fan-out unsolved).
- Confidence: High. Open: none (ratify).

## ADR-02 — Four services initially, S3+S4 physically split later

- Context: §E cluster (workspace+intelligence) is deeply coupled (gateway writes messages; compaction calls gateway; agent↔KB bindings).
- Decision: logical S3/S4 boundary now, one Python deployable until deploy cadence/team size forces the split.
- Reasoning: avoids distributed transactions across the ledger before contract tooling is proven.
- Consequences: roadmap Phase 4 is conditional, not scheduled.
- Confidence: High. Open: split trigger metric (deploys/week or p99 blame).

## ADR-03 — Shared Postgres, schema-per-service

- Context: every table needs one owner; team is single, single-region, local-first.
- Decision: one Postgres 17 instance; schemas `gateway`/`platform`/`workspace`; per-service Alembic chains; no cross-schema FKs (bare UUIDs + APIs — the pattern `kb_phase4`/`agents_p5` already converge on).
- Rejected: database-per-service (no noisy-neighbor/compliance evidence; doubles backup/restore story; forces 2PC or saga for money).
- Confidence: High. Open: graduate only on measured evidence.

## ADR-04 — S1 never touches S3/S4 tables; ledger via append API + outbox

- Context: money correctness must survive the split; Valkey+PG both fail.
- Decision: synchronous `ledger-append` (transactional in owner) on the hot path; outbox→Streams for derived views (rollups, analytics, notify).
- Rejected: direct cross-service SQL (ownership violation); events-for-money (at-least-once cannot carry accounting).
- Confidence: High. Open: none.

## ADR-05 — REST+JSON first for S1→S3/S4; gRPC only on proven need

- Context: team fluency is FastAPI/Pydantic; contracts already Pydantic-shaped.
- Decision: versioned REST+JSON internal APIs; revisit gRPC if codegen strictness or deadline-propagation needs exceed REST.
- Confidence: Medium. Open: latency SLO measurements in Phase 2 decide.

## ADR-06 — Deadline/cancel propagation via headers (OTel later)

- Context: streaming + cancel + reattach semantics must survive service hops.
- Decision: `X-Request-ID` + `X-Deadline-Ms` end-to-end from Phase 0; OTel SDKs in Phase 5; trace rows keep current `traces/spans` model.
- Confidence: High. Open: none.

## ADR-07 — Valkey Streams first; NATS only with a second consumer

- Context: no event exists with two consumers today; Valkey already deployed.
- Decision: outbox relay → Valkey Streams; evaluate NATS JetStream when persistence/replay/fan-out needs exceed Streams.
- Rejected: NATS/Kafka day one (unwarranted broker ops).
- Confidence: High. Open: consumer-count trigger.

## ADR-08 — Deterministic guardrails compile into S1; evaluators stay remote

- Context: sub-ms policy checks must never become network calls; LLM/Laya/moderation already are.
- Decision: port `deterministic.py`+`resolution.py` into S1 as a library fed by policy snapshots; keep Laya/LLM/moderation/JEV behind S4's eval API with per-policy `failure_action`.
- Rejected: guardrails microservice on the hot path (p99 tax on every call); bypass-on-outage (never — `failure_action` decides).
- Confidence: High. Open: snapshot push vs pull cadence.

## ADR-09 — Provider Runtime stays Python until measured bottleneck

- Context: all raw HTTP except boto3/google-auth auth helpers; 10+ contract tests per family.
- Decision: move S2 verbatim; Rust port only on (a) p99 attribution proving adapter overhead, or (b) sustained feature-parity tax. Bedrock/Vertex would use `aws-sdk-bedrockruntime` / `jsonwebtoken`+`reqwest`.
- Confidence: High. Open: benchmark harness (Phase 5).

## ADR-10 — No Kubernetes, no service mesh until evidence

- Context: single team/region, Compose already encodes health/limits/bindings.
- Decision: Compose + per-service healthchecks + caps; revisit on autoscaling or multi-region need.
- Confidence: High. Open: none.
