# Production Readiness Report (V2)

Date: 2026-11-09. Branch `org`. Verdict: **READY WITH CONDITIONS** (not unconditional) — re-affirmed after final round.

Final evidence (2026-11-09): full backend suite **1987 passed** (39 skipped BLOCKED/env; zero source failures — 1 stale pin fixed, laya green in-compose); frontend vitest **498/498**; Playwright areas green (8 harness-env failures: SSRF guard correctly refusing mock endpoints); embd live 768d embed verified post-rebuild; OpenAPI 327 paths; single head `325e07fea96b`; compose 8/8 healthy.

## Green (evidence-backed)

- All 6 phases implemented, reviewed, tested; single migration head `embd_owner_scope`; `alembic check` clean; OpenAPI 327 paths, zero dups.
- Live-verified: Qdrant lifecycle/isolation/migration-rollback, MCP vs real server, E2E workflows, SSRF/upload/injection/credential/race/budget/outage/purge/audit behavior.
- Money paths single-gated; spend fail-closed on all V2 session paths; secrets write-only with fixed mask; 404-oracle tenant isolation; audit tables append-only.
- Full backend suite ~1900 passed; 494 vitest; Playwright green.

## Conditions (must resolve before production traffic)

1. **Live LLM provider**: no provider keys in any env — chat/streaming/agents never executed against a real model. BLOCKED. Provision + run smoke E2E.
2. **Qdrant production**: verification used a scratch container; compose now includes qdrant service (fresh volume) — needs production sizing/persistence/backup sign-off.
3. **embd/ocr model endpoints**: services healthy but adapter URLs unconfigured → all embedding paths fail closed. Configure real endpoints + verify before enabling KB/memory features.
4. **Approval-resume semantics**: DECIDED status quo + documented (Q1 2026-11-09) (see QUESTIONS_FOR_USER.md) — park/approve/resume works, but re-issued calls re-park; decide policy before relying on approvals in production flows.
5. **Retention-sweep cron + durable eval-run worker**: helpers exist, not scheduled. Schedule or accept manual operation.
6. **Agent-scoped traces + scoped idempotency UQ migration**: designed, deferred; derived-key shim in place and tested.

## Accepted risks (documented, monitored)

- Gateway limits fail-open on Valkey outage (pre-existing; counters + overbudget trip-flag monitored).
- DNS-rebinding TOCTOU in egress checks (allowlist narrows; no pinning).
- Qwen3-VL-Embedding-2B + Qwen-VL-OCR remain UNVERIFIED (fail-closed; never default-activated).

## NOT_TESTED

Live model inference quality, OCR model quality, live-MCP stateful sessions, multi-replica behavior, backup/restore procedures.

## Wave-2 changes (2026-11-09)

- embd live with verified model (condition 2 partially lifted for embeddings; adapter URL + seed configured).
- DNS-rebinding ACCEPTED_RISK retired via pinning.
- Q1 decided. New defects D2/D6/D7/D8/D9/D10/D11 fixed + pinned.
- Remaining conditions: live LLM provider keys (/operators responsibility), Qdrant prod sizing/backup sign-off, OCR model endpoint, retention cron scheduling (implemented, needs schedule enablement), eval worker enablement.

## Final verdict (2026-11-09, campaign close)

**READY WITH CONDITIONS.** Full backend suite 2113 passed / 0 source failures; frontend 508/508; live embd/OCR/Qdrant/MCP/E2E verified; Stage-8 review findings all fixed; rasterization + OCR wiring complete (E2E-05/06/07 green, CER 0.000-0.040); missing UIs built (/budgets, routing tab, reliability incl. org).

Conditions carried forward: vendor Qwen models UNVERIFIED (fail-closed); no CI LLM keys; backup schedule + vuln scan are operator tasks; multi-replica untested by design; chat Playwright harness conflict pre-existing.
