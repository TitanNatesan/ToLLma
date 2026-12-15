# EMBD Production Readiness (flexible self-hosted infrastructure)

Date: 2026-11-11. Default model: `BAAI/bge-small-en-v1.5` (MIT, 384d),
live-serving on the shared stack. Evidence: real inference throughout;
hermetic tests labeled; no skipped-as-passing.

## Verdicts

| Area | Verdict |
|---|---|
| Root cause (RC-1..RC-4 + P-01..P-13) | IDENTIFIED |
| Embedding inference (bge-small, local) | VERIFIED |
| Model lifecycle (manager, commit-or-keep) | VERIFIED |
| Backend integration (mgmt API + RAG wiring) | VERIFIED |
| Frontend integration (admin section, live e2e) | VERIFIED |
| Qdrant compatibility (per-model spaces, no mixing) | VERIFIED |
| RAG workflow (ingest→retrieve→citations, local only) | VERIFIED |
| Security (review + fixes + regression tests) | VERIFIED |
| Code cleanup (dead engine removed, coverage ported) | VERIFIED |
| **Production readiness** | **READY WITH CONDITIONS** |

## Conditions (operator actions)

1. **Qwen-2048d serving unverified on this box** — weights cached, switch
   mechanics proven via minilm roundtrip, but live-2048 inference needs a
   host with RAM headroom (or a stop-bge window). Nothing in the default
   path depends on it.
2. **EmbeddingGemma needs license + HF_TOKEN** — verified metadata, gated
   download. Switch is config-only once provided.
3. **Multilingual need → revisit default** — bge-small is English-only
   (documented, accepted for the current workload).
4. **CPU-bounded box** — batch/background image use stays off CPU; `/ready`
   may flap `unhealthy` under full saturation (cosmetic; authenticated
   `/ready` is truthful). ≥16GB host recommended for headroom.

## Proof summary

- Backend full suite (serial, isolated DB): **2186 passed, 0 failed**,
  97 skipped (env-gated live/paid/docker).
- embd in-container: **47 passed / 11 skipped** (deleted-code suites
  ported; live Qwen parts gated, unchanged).
- OCR suites: 25 + 20 pass (PaddleOCR path untouched by this campaign).
- Frontend: tsc clean, **vitest 528**, `next build` ok, Playwright
  mocked 7 + live 3 (admin renders real bge-small 384 READY, no mocks).
- Live E2E: text PDF, scanned PDF (PaddleOCR), mixed routing with per-page
  provenance, tenant isolation, fail-closed paths, cross-space refusal,
  migration plan/rollback — all green against real services.
- `alembic check` clean (no migration — per-model collections, no schema
  change). OpenAPI 336 paths, no dups. Compose config valid.
- Security: reviewer HIGHs fixed + re-verified; residuals documented
  (H1 overcommit, M1 trust scope, L1–L4).
