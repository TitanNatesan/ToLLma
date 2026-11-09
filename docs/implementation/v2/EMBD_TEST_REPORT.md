# embd Test Report (infrastructure campaign)

Model: `nomic-embed-text:latest`, 768 dims, OpenAI-compatible adapter → OpenWebUI. All inference real.

| ID | Category | Scenario | Type | Expected | Actual | Status |
|---|---|---|---|---|---|---|
| E01 | config | model id/dims/source verified | live | metadata matches | 768d, Ollama-backed | PASS |
| E02 | config | stateless adapter (no weights/cache/device claims) | review | honest docs | no false "loaded" | PASS |
| E03 | config | missing/empty/invalid env, bad token/key | live | fail-closed 503/401 | 503 + fail-closed embed | PASS |
| E10–E21 | positive | 12 input varieties (short/multi/para/long/code/md/JSON/unicode/non-EN/mixed/symbols) | live | 200, schema, count, dims, finite | all valid | PASS |
| E22 | quality | determinism same/cross-request/cross-restart | live | exact match | exact (norm 1.0) | PASS |
| E23 | quality | semantic ordering (cat/dog/plant set) | live | pair > cross | .867/.845 > .312/.298 | PASS |
| E24/E25 | provider quirk | N>1 batch; empty string | live | fail-closed 502 | pinned (pre-existing A4/A5) | PASS |
| E26–E35 | negative | validation/auth/model-failure matrix | live | 422/401/404/503/500 taxonomy | correct codes | PASS |
| CFG-E | defect | unknown EMBD_ADAPTER_KIND → bare ValueError 500 | live | actionable 422 | FIXED: 422 INVALID_CONFIGURATION | FIXED |
| E40+ | concurrency | 8 parallel, 10 burst, timeout isolation, restart mid-load (~1.5s recovery) | live | no false 200, recovery | PASS | PASS |
| E50+ | security | auth matrix, no secret echo, isolation, burst | live | 401s, clean logs | PASS | PASS |

Evidence: `backend/tests/test_embd_exhaustive.py` (63 tests; container 52 passed/11 skipped, host 12 passed), `embd/tests/test_engine.py` 27–28 passed. ~130 provider calls. Fix commit: `3f058cc`.
