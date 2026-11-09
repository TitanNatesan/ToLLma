# Embedding Root-Cause Report (internal embd)

Date: 2026-11-09. Model: `nomic-embed-text:latest`, 768 dims, OpenAI-compatible adapter → OpenWebUI. All inference real.

## What was failing

1. **R1 — `/ready` true with dead adapter (CONFIRMED, FIXED).** Repro: throwaway embd container with `EMBD_ADAPTER_URL=http://127.0.0.1:9` → `/ready` 200 `{"ready":true}` while `/v1/embed` 502'd. Root cause: readiness reflected registry presence only, never probed the adapter. Fix: `embd/src/embd/api/router.py` — `_ready_body` now probes each servable row's adapter `health()`; ready iff ≥1 healthy, else 503 (unauth verdict-only, authed detail). Regression: `backend/tests/test_embd_rootcause.py` (2 tests). Shared service untouched during proof; rebuilt + verified post-fix.
2. **Bare model id 500s (provider behavior, documented).** `nomic-embed-text` → provider 500; `nomic-embed-text:latest` → 200. Root cause: Ollama requires the tag. Registry/seed must use exact provider ids; code never strips tags. No fix (correct fail-closed).
3. **N>1 batch returns 1 vector (upstream quirk, fail-closed).** Root cause: Ollama deployment limitation. Adapter refuses count mismatch (502), never misaligns. Callers send singles. No fix.
4. **Unknown adapter kind → bare ValueError 500 (FIXED earlier).** Now 422 INVALID_CONFIGURATION.

## Why external works while internal failed (where reproduced)

No architectural divergence: internal path adds registry pin + Bearer + L2 normalization + taxonomy mapping on top of the same `{model,input}` provider contract. Every observed internal failure traced to (a) readiness not probing the adapter (R1, fixed), (b) provider-side limits surfaced with clearer codes, or (c) exact-id requirements. The raw-vs-L2 norm difference (22.8 vs 1.0) is by design (row `normalize=True`).

## Three-layer evidence

- Direct model: 200 single (114–212ms, 768d, finite, deterministic), batch N=2/3 → 200 with nvec=1, empty → dims-0 200, ~8.1k chars → 500 context-length, bare id → 500, unknown → 500, bad key → 401.
- embd API: single 200 (~200–530ms, norm 1.00000), batch N>1 → 502, empty list → 422, oversized → 422, unknown key → 404, auth matrix all 401 no-leak, unparseable/mismatch → 503/500 taxonomy, dead adapter → 503 ready + 502 embed, restart ~1s recovery with determinism intact.
- Full ToLLma path: pin → `kb_chunks__nomic-embed-text-latest` 768/Cosine → 3 ingests → retrieve top-1 correct (0.6831).

## Fixes + regressions

R1 (`embd/src/embd/api/router.py` + `test_embd_rootcause.py`); CFG-E (422 adapter kind, earlier). Qdrant compatibility: `check_space` 422 refuses cross-space writes; migration dual-write/backfill/cutover/rollback verified live.

## Remaining limitations

Upstream N>1 + ~2k-token context (operator: chunk below limit, single-input callers); no paid-provider verification (zero paid calls by policy).
