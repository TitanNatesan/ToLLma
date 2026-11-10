# Embedding Timeout Root-Cause Report

Date: 2026-11-10. Stack stopped cleanly for investigation (containers/volumes/data
preserved); pre-stop baseline: `tollms-embd` at ~417% CPU (4/4 cores saturated)
with ~1.3GiB RSS while serving, flagged `unhealthy` by its own healthcheck.

## RC-1 (model): 2.1B VLM on CPU sets a seconds-per-input floor

`Qwen/Qwen3-VL-Embedding-2B` via sentence-transformers CPU bf16
(`embd/src/embd/engine/adapters.py:504-507`, `encode` per call `:515-524`).
Measured: warm text ~4–13s, full-res image ~11 min. Inputs up to 15k chars
(`api/schemas.py:11`) hit superlinear attention; ordinary ≤8k-char chunks are
multi-second each. A smaller model fixes the constants, not the structure.

## RC-2 (runtime): single worker, no admission control, dead batching

Single uvicorn worker (`embd/Dockerfile:24`); `_LOCAL_LOCK` guards creation
only — encode/embed take no semaphore/queue, so concurrent requests contend
for all CPUs (the observed 417%). `encode_batch_size=8` never exercised
(backend sends singletons); `embed_batch(max_batch=128)` just loops.

## RC-3 (service): readiness IS a full inference under a 3s probe

`health()` runs a real encode (`adapters.py:535-540`); `/ready` calls it per
row (`api/router.py:86-113`); compose probes `/ready` with `timeout: 3s`
(`docker-compose.yml:86-93`). Any real inference exceeds 3s → busy-but-serving
reports `unhealthy`. No busyness vs dead distinction.

## RC-4 (integration): sequential per-chunk HTTP fan-out

`indexing.py:131-147` embeds one chunk per POST, strictly serial (plus 2× for
dual-write migration). `EmbdClient timeout=300` vs 50 chunks × ~8s ≈ 400s;
`INGEST_STEP_TIMEOUT_S=600` fails large docs regardless. Guards (4MiB total,
128 count, 15k chars/item) cap abuse but admit single requests that hold the
lone worker for minutes (head-of-line blocking incl. `/ready`).

## Secondary findings (stopped-state inspection)

- embd logs inference path silently: no per-request latency/timeout/queue
  lines (only uvicorn access lines) — failures leave no structured trace.
- Backend logs (116k lines) contain zero ingest/embed/timeout lines for the
  failing runs — same observability gap.
- `tollms-embd` was found restarted (Up ~45s, healthy) after the ordered stop —
  an external actor restarted it mid-investigation; noted, not pursued.

## What a smaller model fixes vs architecture

Smaller text-only model (bge-small: ms–hundreds-of-ms, 127MB, 384d) fixes
RC-1 magnitudes. Still required regardless: bounded inference concurrency
(RC-2), loaded-flag readiness instead of per-probe inference (RC-3), chunk
batching per request + input bounds + separate query/ingest timeouts (RC-4),
per-request logging (secondary). Timeout increases alone are explicitly NOT
the fix.

## Decision

Default: `BAAI/bge-small-en-v1.5` (MIT, immediate). `google/embeddinggemma-300m`
verified as the quality pick but GATED (license acceptance + HF_TOKEN, neither
present) — supported via config-only switch once the operator provides them.
