# Final Release Checklist

Date: 2026-11-09. HEAD `org`. Single Alembic head `325e07fea96b`. OpenAPI 329 paths, 0 dups.

## Code complete

- [x] Rasterization pipeline (pypdfium2, per-page native/OCR routing, merge + provenance, no dup chunks)
- [x] OCR production config wired + verified live (E2E-05/06/07, CER 0.000–0.040)
- [x] Prompt associations (bind/resolve/render + publish validation)
- [x] /budgets UI, key routing tab, reliability panel (personal + org)
- [x] Prompt/budget write authz; approval-resume policy documented (Q1)
- [x] DNS pinning; memory sweep + Qdrant drops; eval worker authz
- [x] Scoped idempotency UQ migration landed (shim removed)

## Tests green

- [x] Backend full suite: 2113 passed, 0 source failures (2 fixed: boundary engine move, deterministic OCR test)
- [x] Frontend vitest 508/508; Playwright new screens 12/12 + 11/11
- [x] Live suites: embd (63), OCR (43+33), E2E (15), MCP (15), security (17+29)
- [x] Migration: fresh/upgrade/downgrade/re-upgrade verified; `alembic check` clean
- [x] Compose config valid; 8/8 services healthy post-restart

## Known limitations (not release-blocking)

- [ ] Qwen3-VL-Embedding-2B + Qwen-VL-OCR vendor models UNVERIFIED (fail-closed; surrogates verified)
- [ ] No live LLM provider keys in CI (chat E2E live-gated; FakeAdapter plumbing + manual live runs green)
- [ ] Chat Playwright spec harness conflict (mock URL refused by SSRF guard — correct behavior, pre-existing)
- [ ] Multi-replica NOT_TESTED (single-instance documented)
- [ ] Dependency vulnerability scan needs networked `pip-audit` run
- [ ] Backup/restore verified on scratch; production schedule is operator task

## Verdict: READY WITH CONDITIONS (see PRODUCTION_READINESS_REPORT.md).
