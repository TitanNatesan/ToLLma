# EMBD Code Cleanup Report (PART 6)

Date: 2026-11-10. Rule: remove only with all references checked (code, tests,
config, docs); never delete user data, collections, caches, migrations, or
active provider adapters.

## Removed

1. `embd/src/embd/engine/defaults.py` (72 lines) — dead Qwen-only seed module.
   - Evidence: zero production importers (`grep engine.defaults embd/src` →
     none); its env knobs (`EMBD_QWEN3_VL_DIMS/METRIC`) no longer wired to
     anything; manager/catalog is the live path.
   - Tests ported, not deleted: `test_engine.py::test_qwen_seed_contract…` →
     `test_qwen_catalog_spec_and_live_dims_policy` (pins revision/license/
     hint/caps + asserts `dimensions` NOT in `ModelSpec` fields — the
     anti-hardcode policy as executable coverage); `test_local_engine.py`
     seed fixtures inlined via `_qwen_row()` + `test_catalog_covers…`.
   - Verification: embd in-container suite 66 passed / 11 skipped post-removal.

## Explicitly retained (with reason)

| Item | Reason |
|---|---|
| `POST /v1/embed` legacy route | Compat shim; strict identity since P-12 (retired keys 404+hint, only `platform-default` aliases). Covered by contract tests. |
| Qwen adapter + `POST /v1/embed-image` | Supported catalog model (multimodal); 422 unless active model multimodal. |
| `openai-compatible` + `custom` adapter kinds | Required third-party replacement surface (mission §1.4). |
| `EMBD_URL` fallback in backend clients | Deployment compat; canonical `EMBEDDING_BASE_URL` first. |
| `api/embedding_models/` registry CRUD | Platform registry (DB rows, ownership, pricing) vs `api/embedding_service/` runtime management — different layers, both live. No duplication found. |
| `EMBD_PLATFORM_DEFAULT` resolution chain | Fail-closed default chain (resource pin → override → org → platform), covered by resolution tests. |
| Nomic/OpenWebUI test paths | Third-party provider verification (skipped without creds, never blocking). |
| Old Qdrant collections (`nomic-*`, `qwen-*`) | User data; migration flow preserves them. Never deleted. |
| `trust_remote_code=True` on Qwen adapter only | Required by Qwen2/3-VL modeling; ST text models load with `False` (M3 fix). |
| Frontend `MigrationPanel` + `useKnowledge` embedding refs | Live migration-warning surface, not dead code (graph-verified neighbors). |

Verification post-removal: embd in-container 47 passed / 11 skipped (live
Qwen parts gated, unchanged); backend contract-drift test green; full
backend suite 2186 passed / 0 failed; frontend vitest 528 + Playwright
embedding specs (mocked 7 + live 3) green.

## Executed post-suite (was queued): old-engine removal — DONE, verified

Deleted (runtime-unreachable — router uses only `manager`):
- `embd/engine/service.py` (old `EmbeddingService`)
- `embd/engine/resolution.py` (old precedence chain)
- `embd/api/service.py` (`InMemoryRegistry`/`build_engine`/
  `default_adapter_factory`, incl. stale `EMBD_ADAPTER_KIND` handling)
- Remote adapter classes + `build_adapter` + `ADAPTER_KINDS` + `_default_parse`
  from `adapters.py` (Qwen local adapter, ABC, health/metadata, decode,
  cache helpers retained — live Qwen path)
- `ADAPTER_KIND/URL/KEY` + `PLATFORM_DEFAULT` env surface (nothing reads them;
  third-party embedding lives in backend gateway adapters)
- `test_engine.py` rewritten to live-code coverage only (types taxonomy +
  catalog policy); `test_local_engine.py` ported to manager/router contract

## Compatibility impact

None. All removals are internal (dead modules) or test-local. Public contracts
unchanged: `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, `/v1/status`,
`/v1/models`, admin routes, backend mgmt routes — all verified post-removal
(embd 47/11 in-container, backend 2186/0, frontend 528 + e2e).
