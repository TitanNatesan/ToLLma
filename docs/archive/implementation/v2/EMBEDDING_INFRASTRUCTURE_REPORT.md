# Embedding Infrastructure Report

- Service: mountable `api/embd` app (POST /v1/embed, GET /v1/models, health/readiness), internal Bearer auth, single-process-first (no compose change).
- Resolution: resource-pin → user → org → platform-default; explicit-wins; unknown/inactive/unverified→404/503; capability-checked (text vs multimodal); dims-guarded; L2-normalized; batched ≤128.
- Registry: `embedding_models` table; admin-gated writes; deployment_ref redacted; identity-change guard with live refs; status defaults disabled.
- Session probe: POST /api/v1/embedding-models/{key}/test (dims+latency only), pool-gated, 30/min throttle, throttled+logged.
- Default: Qwen3-VL-Embedding-2B recommended, UNVERIFIED (`is_active=false`, dims NULL → refuses embeds); verification runbook in defaults; nothing invented (models.dev unreachable from host).
- Migration: per-space mapping rows + state machine; single-UPDATE cutover; rollback; retire.
- Evals: Recall@K/P/MRR/NDCG/latency/cost harness; recommendation-only comparisons.
- BLOCKED: live inference (no model access); 2 skips.
