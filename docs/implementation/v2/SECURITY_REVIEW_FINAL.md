# Security Review — Final (production readiness campaign)

Date: 2026-11-09. Scope: full tree + wave fixes (prompt/budget authz, raster hardening, apiBase, org reliability, DNS pinning, memory sweep, eval worker authz).

## Verified this round

- Prompt library writes gated (create/publish/rollback/archive/bind; agent-side editor on bind); reads unchanged; 404-oracle preserved.
- Budget pool writes gated on `Budgets.Update` (org), owner-only (user/key); reads + events member-visible.
- Raster: single shared PdfDocument, serial worker, per-page + total deadlines, timeout clamped >0, handles always closed; no unbounded disk (in-memory only).
- OCR attribution: unknown pages dropped + partial warning, never misattributed to last page.
- apiBase: no synthesized `host:8000` anywhere (api, budgets, admin, trust, apiKeys, guardrails, health stream); env-driven with localhost fallback.
- Org reliability visible under existing Providers.Read gate.
- Memory zero-retention personal branch scoped (`org_id.is_(None)`); recall filters sensitive pre-decrypt; sweeper drops Qdrant points.
- Eval worker authorizes targets per owner scope before execution (confused deputy closed).
- Idempotency: bounded failed-path, 422 on shape-bad keys, scoped UQ lookups with explicit unscoped opt-in.
- Health 503 on DB outage (no traceback spam); error bodies generic server-side.
- Docs scrubbed of live infra IP; secret-pattern grep clean; .env.example covers raster + OCR knobs.

## Residuals (accepted, monitored)

- Gateway limits fail-open on Valkey outage (pre-existing; counters + overbudget trip-flag).
- DNS pinning is process-global lock (correct, slight contention under parallel tool load).
- Backend compose cap 4g/2cpu is a backstop pending measured profiling.
- Chat Playwright spec blocked by harness-vs-SSRF conflict (mock-LLM URL correctly refused; pre-existing env limitation, not product).

## Verdict: no open Critical/High. Security sign-off for READY WITH CONDITIONS.
