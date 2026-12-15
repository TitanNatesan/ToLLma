# EMBD Test Matrix (model-agnostic service, bge-small default)

Type key: H=hermetic (mocked/isolated), L=live (real local inference, bge-small
unless noted). Skips labeled `gated` need weights/cache; `env` need flags.

## Model lifecycle

| Area | Scenario | Type | Result |
|---|---|---|---|
| config | defaults pin bge-small; unknown model/device/precision rejected | H | PASS (test_model_agnostic 22) |
| lifecycle | READY only after test inference; /ready cheap flag, no probe inference | H+L | PASS |
| startup | unconfigured/missing cache fail closed; offline reload from cache | H+L | PASS |
| gated model | gemma without HF_TOKEN → actionable error | H | PASS |
| switch | commit-or-keep; failure preserves active; allowlist 422; dims from live | H+L (minilm roundtrip) | PASS |
| restart | READY with zero re-downloads | L | PASS |

## API

| Area | Scenario | Type | Result |
|---|---|---|---|
| embeddings | single/batch/query-vs-doc, dims 384, norm 1.0, determinism | H+L | PASS |
| guards | batch/bytes/item caps, unknown model 404, retired alias 404+hint, legacy compat + Deprecation | H+L | PASS |
| images | 422 unless active multimodal; corrupt/oversize/empty/auth edges | H+L | PASS (Qwen joint-space ordering live) |
| admin | download/switch/benchmark/downloads + auth matrix + benchmark byte guard | H+L | PASS |
| contract drift | backend payload keys == embd schema fields | H | PASS (test_embd_contract_drift) |
| status honesty | serves SERVING model post-switch (P-03 regression) | H+L | PASS |

## Security / negative

401 (no/bad token, all routes incl. admin) · 422 oversized/empty/unknown ·
revision traversal + path escape · disk preflight · token-via-kwarg (no env
leak) · socket-blocked no-dial-out · OCR enum fix · H — all PASS.

## RAG / Qdrant / migration

Text PDF → 384d → retrieve + citations · scanned PDF via PaddleOCR → embed →
retrieve · kind sanity · tenant isolation · failed-ingest retry · plan with
catalog-hint dims + affected-collections (active space included) · live
cross-space refusal (384 vs 2048) · dual-write/backfill/cutover/retire mechanics
· per-page extraction_method provenance (V-05) — L, all PASS (rag_local_verify
8/9 + bge_rag 10/10; V-05 fixed via stamping, not relaxation).

## Qwen-2048d serving — explicitly NOT re-verified (deferred, not skipped silently)

Weights cached; box can't hold it under the 2g cap while serving bge. Qwen
batteries gated with message. Switch mechanics proven via minilm roundtrip.
Operator action: GPU/RAM host or stop-bge-serve-qwen window for live-2048 proof.

## Full regression

Backend full suite (serial, isolated DB, 2026-11-11): **2186 passed,
0 failed**, 97 skipped (env-gated: live providers without creds, docker-CLI
host tests, backend self-restart). Frontend: tsc clean, vitest 528 green,
`next build` ok, Playwright embedding specs mocked 7 + live 3 green.
