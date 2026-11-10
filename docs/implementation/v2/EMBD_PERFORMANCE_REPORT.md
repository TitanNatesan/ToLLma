# EMBD Performance Report (bge-small-en-v1.5 default)

Box: 16× Ryzen 7 5700U CPU-only, 13.8GB RAM. Caveat: shared dev box —
numbers measured under desktop/load contention; re-measure on quiet iron
before treating any latency as a baseline.

## bge-small-en-v1.5 (float32 CPU, live)

| Metric | Value |
|---|---|
| Download | ~127MB safetensors (one-time; marker prevents re-pull) |
| Cold start (fresh process, warm cache) | ~30–67s (torch import dominated) |
| Warm single query / document | 210ms / 384ms |
| Batch-32 (one request) | ~622ms (~19ms/input) |
| Concurrency-4 (4 singles) | ~3.8s total (~serial, single worker) |
| `/ready` probe | ~13ms (flag, no inference) |
| RSS | ~0.36–0.4GB steady, 1.13GB peak (post-switch churn) |
| dims / norm / determinism | 384, L2 1.0, exact repeat equality |

## Previous default (Qwen3-VL-Embedding-2B, bf16 CPU — retired as default)

Text 4–13s single, full-res image ~11 min, RSS 3.4 loaded / 5.1 peak,
cold 16–40s. Weights (4.3GB) REMAIN cached; Qwen stays a supported catalog
model for GPU hosts (switch path proven via minilm roundtrip mechanics).

## Benchmarked alternatives (verified metadata, not load-tested here)

- `google/embeddinggemma-300m`: 768d, 2048 ctx, ~1.27GB, 100+ langs, best
  quality in class — BLOCKED on gated license + HF_TOKEN (operator action).
- `paraphrase-multilingual-MiniLM-L12-v2`: 384d, 128 ctx (lossy — chunking
  mandatory), ~449MB, Apache-2.0 — permissive fallback, weaker quality.
- Selection: bge-small (MIT, 127MB, 512 ctx, English) — fastest CPU,
  comfortable on this box. Multilingual requirement → revisit Gemma
  (license) or MiniLM (quality/context tradeoff). English-only limitation
  documented and accepted for the current (English) document workload.

## Timeout posture (post-RC fixes)

Client 300s / step 600s are now ample (single slow call ≈ 0.4s, batch-32 ≈
0.6s). Timeouts were a symptom of RC-1 constants, not the disease; the
disease (admission control, readiness honesty, fan-out) is fixed structurally.
