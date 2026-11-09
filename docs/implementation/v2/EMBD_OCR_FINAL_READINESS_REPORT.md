# embd + OCR Final Readiness Report

Date: 2026-11-09. Branch `org`.

## embd: VERIFIED (production-capable with noted conditions)

Actual inference mandatory and done: `nomic-embed-text:latest`, 768 dims, live via OpenAI-compatible adapter. Positive battery, determinism, semantic ordering, input handling, negatives (422/401/404/503/500 taxonomy), auth, concurrency (bursts, restart mid-load ~1.5s recovery), failure recovery, backend+Qdrant integration — all PASS. One defect fixed (CFG-E). Upstream quirks fail closed + pinned.

Conditions: provider batch N>1 unsupported (single-input callers only); model id must carry `:latest` tag (registry rows must use exact provider ids); embd seed comes from operator env (`EMBD_SEED_*`), not the DB.

## OCR: CONDITIONALLY VERIFIED (inference proven, deployment unconfigured)

Real inference proven through the full service path (PNG/JPEG/multipage/table, CER 0.000–0.391, provenance intact) against a vision-capable endpoint — but that endpoint wiring was test-only. Production config missing: `OCR_BASE_URL` + `OCR_MODEL` (+ credential if needed) + `OCR_CAPABILITY_CONFIRMED=true`. Until set, the service correctly reports `/ready` 503 and fails closed. Native extraction, routing, negatives, security, resilience all PASS. One defect fixed (transient retry).

## Overall

Both services execute real inference, fail closed correctly, and integrate with backend+Qdrant. No fake vectors, no fabricated text, no silent fallbacks anywhere. Remaining work is operational (endpoint provisioning + config), not architectural.
