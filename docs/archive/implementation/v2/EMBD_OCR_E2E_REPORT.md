# embd + OCR E2E Report (infrastructure campaign)

`backend/tests/test_infra_e2e.py` — 15 live-gated tests (11 in-compose + 4 host-only restarts).

| Workflow | Result |
|---|---|
| A — native doc → chunk → live embd → Qdrant → retrieval → citations | VERIFIED (method=native-text, 768d, correct collection) |
| B — scanned doc → OCR | VERIFIED fail-closed contract via REAL OcrClient (MODEL_NOT_CAPABLE); positive path covered in OCR battery via viable vision endpoint |
| C — OCR failure → no fabricated chunks → fix → retry succeeds | VERIFIED |
| D — embedding failure (dead embd) → job failed, not false-indexed → restore → retry | VERIFIED |
| E — model change 384↔768: dims validated, migration safeguards, backfill/cutover/rollback, no space mixing | VERIFIED (synthetic 384d vectors for mechanics; cross-check 422 live) |
| Concurrency | 10× parallel embeds, parallel uploads, mid-load restarts (embd/ocr/qdrant/backend) — no leakage/starvation/deadlock; data survives |
| Resilience | qdrant restart (volume persists), backend restart recovery, readiness accuracy throughout |

Defects fixed: mapping rows minted when embed throws pre-queue (bookkeeping was lost); ingest retry replaces stale chunk/mapping rows instead of 500ing (422 guard when live rows exist). Commit `dbe2ef0`.
