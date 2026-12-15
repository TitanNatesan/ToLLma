# Embedding Problem Register

Date: 2026-11-10. Consolidates the side-agent seam report + reviewer findings.
Background fix stream in flight for FIX-IN-PROGRESS items; nothing here is
closed until re-verified (PART 12 Stage 3+).

| ID | Description | Root cause | Affected files | Severity | Fix strategy | Regression test | Status |
|---|---|---|---|---|---|---|---|
| P-01 | Backend sends `inputs`, embd expects `input` → all backend text embeds 422 | Parallel implementation without a shared schema authority | `backend/.../embeddings/client.py`, `embd/.../api/schemas.py` | CRITICAL | Canonicalize on embd `input`; backend sends `input`; contract test on `EmbeddingsIn.model_fields` | backend↔embd wire test | FIX-IN-PROGRESS |
| P-02 | Registry key vs deployment ID mismatch → 404 on live RAG | Sanitized registry key treated as embd model id | `api/kb/service.py` `_default_embed_*`, `embedding_models/service.py` probe | CRITICAL | Send deployment (raw HF) id from `deployment_ref`; single canonicalizer; default key = sanitized form | Fake-transport wire assert | FIX-IN-PROGRESS |
| P-03 | `/v1/status` reports configured, not serving model | `manager` reads `config.model_id` instead of active | `embd/.../engine/manager.py` | CRITICAL | Report `active.model_id`; status-follows-switch test | switch→status test | FIX-IN-PROGRESS |
| P-04 | Plan dims-blind for inactive targets | Catalog dims deliberately unpinned; no planning hint | embd `manager/catalog`, backend plan | HIGH | Static `dimensions_hint` for planning only; `dimensions_source` labeled | plan-vs-Qwen test | FIX-IN-PROGRESS |
| P-05 | Benchmark triple mismatch (`texts` vs `inputs`) | Three layers, three shapes, no translation | frontend service, backend mgmt service+client, embd router | HIGH | Canonical `texts` end-to-end (backend adapts) | full-chain benchmark test | FIX-IN-PROGRESS |
| P-06 | Frontend/backend admin drift (no GET /models, shape drift) | UI built to brief contract, backend to its own | frontend `embeddingService.ts`, backend mgmt router/schemas | HIGH | Align frontend to backend source (authority); add GET /models proxy | live unmocked e2e | FIX-IN-PROGRESS (frontend done) |
| P-07 | OCR enum repr leak (`ErrorCode.VALIDATION_ERROR`) | `str()` on str-enum in API boundary | `ocr/.../engine/service.py` | MEDIUM | Use `.value` | existing p05 test | FIX-IN-PROGRESS |
| P-08 | Stale `test_embd_exhaustive.py` (old registry/`_seed_rows` asserts) | Contract retired, tests not updated | `backend/tests/test_embd_exhaustive.py` | MEDIUM | Update to new contract; keep meaningful coverage | file green | OPEN (owner: tester) |
| P-09 | Stale `test_embd_rootcause.py` readiness body asserts | `/ready` schema now `{ready,lifecycle,last_validate_ts}` | `backend/tests/test_embd_rootcause.py` | MEDIUM | Update asserts, keep failure coverage | file green | OPEN (owner: tester) |
| P-10 | Revision validation missing (traversal/disk-fill) | `revision` free-form into snapshot/marker paths | embd manager/downloader/schemas, backend schemas | HIGH | `^[A-Za-z0-9._-]{1,64}$` both sides + abspath containment | traversal-attempt tests | FIX-IN-PROGRESS |
| P-11 | Benchmark/guards incomplete (no byte cap, no quota, no mem gate) | Guards added to embed path only | embd router/downloader, catalog specs | HIGH | `_check_bytes` on benchmark; disk preflight (`EMBD_MIN_FREE_GB`); per-spec `min_mem_gb` warning | guard tests | FIX-IN-PROGRESS |
| P-12 | Legacy `/v1/embed` silently substitutes retired keys | Alias maps any retired key → active, 200 with foreign vectors | `embd/.../api/router.py` | HIGH | Drop Qwen alias (404+hint); keep `platform-default` alias | alias tests | FIX-IN-PROGRESS |
| P-13 | `trust_remote_code` global, HF_TOKEN env mutation, unbounded prefixes | Convenience defaults in new runtime | embd runtime/downloader/config | MEDIUM | Per-model trust (Qwen only); token via call args; seq/prefix clamps | import-path tests | FIX-IN-PROGRESS |

## Not problems (verified, do not fix)

- `/v1/status` Bearer-gated; `/ready` leaks only lifecycle enum (reviewer explicit non-issue).
- `kind` query/document routing is `Literal`-typed both layers; no prompt smuggling.
- Incomplete-model READY prevented by test-inference gate (live-verified).
- H1 mem overcommit, L1–L4 minors: accepted residual risks (see readiness report).
- Prior-cycle 20 full-suite failures: triaged — contention flakes (concurrent suites vs single worker), stale expectations (P-08/P-09), since-fixed mocks; NOT product regressions (debugger report 2026-11-10).

## Resource baseline (PART 2.1, this machine)

16× AMD Ryzen 7 5700U CPU, 13.8GB RAM (~5.5GB free at audit), NO GPU
(`nvidia-smi` absent), 216GB disk free. Model caches: embd 7.6GB (Qwen
4.3GB + bge + minilm), ocr 22MB. All 8 compose services healthy at audit.
