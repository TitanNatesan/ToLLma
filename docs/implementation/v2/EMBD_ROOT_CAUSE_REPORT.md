# EMBD Root-Cause Report (consolidated)

Date: 2026-11-10. Supersedes the Qwen-era `EMBEDDING_ROOT_CAUSE_REPORT.md`
for the model-agnostic service (kept as history).

## Timeout root causes (PART 4 evidence)

| ID | Cause | Evidence |
|---|---|---|
| RC-1 | 2.1B VLM on CPU: seconds-per-input floor (text 4–13s, full-res image ~11 min) | Pre-stop `embd` at 417% CPU; `LOCAL_DEPLOYMENT_GUIDE` measurements; debugger report |
| RC-2 | Single uvicorn worker, no admission control, dead batching knob | `Dockerfile` (no `--workers`); no semaphore pre-fix; `encode_batch_size` never exercised |
| RC-3 | `/ready` ran a full inference under a 3s probe → false `unhealthy` when busy | Health logs; `manager.health()` pre-fix called `_warmup` per probe |
| RC-4 | Sequential per-chunk HTTP fan-out vs 300s client / 600s step caps | `indexing.py` pre-fix loop; 300s timeout signatures in suite failures |

Fix validation: RC-1 → bge-small (210–384ms warm vs 4–13s); RC-2 → semaphore
+ internal batching (batch-32 in 622ms); RC-3 → loaded-flag `/ready` (~13ms,
no probe inference, hermetic + live asserted); RC-4 → 32/request batching
(indexing + dual-write paths), per-chunk partial failure preserved.

## Integration seam root causes (P-01…P-13)

Parallel implementation without a shared schema authority produced three
contract families (brief contract, embd reality, backend reality). All 13
register entries resolved: wire keys (`input` canonical), deployment-vs-
registry identity split (raw HF id on wire, sanitized key in DB/Qdrant),
status honesty (serving model), catalog dims hints (planning only),
benchmark `texts` end-to-end, admin allowlist + revision/path guards,
benchmark byte caps, legacy-alias strictness, trust scoping, token hygiene,
locks, disk/memory preflights, OCR enum serialization, stale-test ports.

## What model replacement alone did NOT fix

RC-2, RC-3, RC-4 are architectural and model-independent (a fast model only
moves the N at which sequential fan-out exceeds caps). All three fixed
structurally; bge-small makes the constants comfortable on this CPU box.

## Residual

- Concurrency still serializes on one worker (concurrency-4 ≈ 4× single) —
  accepted: correct + bounded beats fast + unbounded here.
- Qwen-2048d serving unverified on this box (2g cap); weights cached, switch
  path live-proven via minilm roundtrip.
