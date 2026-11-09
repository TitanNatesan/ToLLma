# Live Integration Report (V2)

Date: 2026-11-09. Branch `org`. Method: independent audit + live envs + E2E sweep + security sweep. Mocks never reported as live.

## Stage 1 — Audit: VERIFIED with gaps

All 6 phase commits present; single head (now `embd_owner_scope`); OpenAPI 327 paths; every claimed module exists and is wired except by-design-unwired embd/ocr sub-apps (now standalone services). Gaps found: (L1) no user-level embedding registration → FIXED (owner-scoped rows, committed); (L2) KB pin accepted disabled rows → FIXED (422 at pin); (L3) stale frontend CAP_FILTERS → OPEN; agent_runs router anomaly → works, noted.

## Stage 2 — Environments

Postgres/Valkey/backend/frontend/laya (compose, healthy). Qdrant v1.12.4 test container :6333. embd :8002 + ocr :8003 (standalone images, healthy, data routes 401). Real vectors: fastembed bge-small-384 + bge-base-768. No provider keys, no VLM access, no live MCP server in env (ran own FastMCP).

## Stage 3 — AI infra

| Item | Status |
|---|---|
| Qwen3-VL-Embedding-2B identity/dims/encoding | BLOCKED (no access; UNVERIFIED flag held) |
| Surrogate embedding E2E (384d, real Qdrant) | VERIFIED (`test_live_qdrant_verify.py` 3/3) |
| User-level alt model config | VERIFIED (L1, 6/6 tests) |
| Migration + rollback live (384→768) | VERIFIED (dual-write/backfill/cutover/rollback/retire, collection dropped) |
| Cross-tenant vector isolation | VERIFIED (zero foreign points/text both directions) |
| OCR native path | VERIFIED (pre-existing + sweep) |
| Qwen-VL-OCR inference | BLOCKED (no VLM access) |
| MCP vs real FastMCP server | VERIFIED (discovery/invoke/timeout/errors/validation; 15 tests) + 2 fixes (Accept header, isError fail-closed) |

## Stage 4 — E2E (`test_live_e2e_sweep.py`, 6 passed)

Provider→model→prompt→KB→upload→ingest→index→retrieve→citations VERIFIED where live; agent create/invoke/tool/approval/resume VERIFIED as workflow with fake model (PLUMBING-ONLY for model steps); memory/eval/traces VERIFIED; authZ negatives VERIFIED (404s, 422 pin, 401 revoked key); routing audit rows VERIFIED; budget breach 429 + holds VERIFIED. Open decision: approval-resume execution gap (see QUESTIONS_FOR_USER.md).

## Stage 5 — Security/reliability (`test_live_sec_reliability_org.py`, 17 passed)

SSRF blocked (10 literals, 0 loopback hits, redirect killed at hop 1) — DNS-rebinding TOCTOU ACCEPTED_RISK (documented). Malicious uploads 413/422/failed-job, 0 chunks. Injection served as framed data, secrets redacted. Credentials: fixed mask only. Idempotency races FIXED (2 defects: double-execution, upload 500). Budget: 10/20 admitted at cap, atomic. Outages fail closed (Qdrant) / documented fail-open (Valkey) / 503 (auth paths). Purge verified by read-back; audit read-only. Full suite 1906 passed.

## Commands (representative)

```bash
TOLLMS_TEST_DB=tollms_test_live2 VALKEY_DB=12 POSTGRES_HOST=localhost VALKEY_HOST=localhost QDRANT_URL=http://localhost:6333 .venv/bin/pytest tests/test_live_qdrant_verify.py -s  # 3 passed
docker compose exec -e TOLLMS_TEST_DB=tollms_test_mcp -e VALKEY_DB=12 backend pytest tests/test_live_mcp_verify.py -q  # 15 passed
TOLLMS_TEST_DB=tollms_test_e2e VALKEY_DB=14 ... pytest tests/test_live_e2e_sweep.py -s -q  # 6 passed
docker compose exec -e TOLLMS_TEST_DB=tollms_test_sec -e VALKEY_DB=15 backend pytest tests/test_live_sec_reliability_org.py -q  # 17 passed
```
