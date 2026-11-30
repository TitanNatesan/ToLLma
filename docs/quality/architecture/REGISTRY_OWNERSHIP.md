# Model Registry Ownership Matrix (DB-10)

Source: `docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md` DB-10 + read-only verification 2026-11-30.
Rule: **provenance is never deleted to resolve dangling joins.** Nullable/logical links below are by design.

## Owners

| Table (model) | Owns | Key facts |
|---|---|---|
| `canonical_model` (`models/canonical_model.py:22`) | Upstream `models.json` identity only (name/family/dates/open-weights). Sync-owned, never hand-edited. No pricing. | Parent. UQ `canonical_id` (`:25`). |
| `model_repository` (`models/model_repository.py:27`) | Global provider-agnostic source of truth: pricing/caps/limits/endpoints + `raw_source_payload`/`metadata_`. Sync-owned, never hand-edited. `model_key` never rewritten. | UQ `model_key`. Joins: `canonical_id → canonical_model.canonical_id` nullable `SET NULL` (`:50-52`); `catalog_slug` logical string, nullable, **no FK** (`:44-46`); `RepositorySource` children `CASCADE NOT NULL`. |
| `model_repository_sources` (`:130`) | Per-source attribution, rebuilt every sync. Fail-closed: no rewrite on empty/failed fetch. | `model_repository_id → model_repository.id` `CASCADE NOT NULL`. |
| `provider_catalog` (`models/provider_catalog.py:17`) | EXTERNAL discovery metadata only, credential-free. | No FKs. `slug` live-partial-UQ — unsuitable as FK target; keep logical link. |
| `providers` (`models/provider.py:35`) | User connections + sealed credentials (`credentials_encrypted`, `credentials_kek_id`). No FK to catalog by design. | Owner scope by `org_id` NULL-ness. |
| `models` / `AIModel` (`models/registered_model.py:97`) | Operational registry: per-connection usable models. Live columns are user overrides; originals snapshotted in `metadata_["repository_snapshot"]`. | `provider_id → providers.id` NOT NULL (no `ondelete`; soft-delete + live-provider filter hide orphans — do NOT add `CASCADE`); `repository_model_key` logical, nullable, **no FK** (snapshot must survive deactivation). |
| `embedding_models` (`models/embedding_models.py:48`) | Independent platform/BYOK embedding catalog, owner-scoped (both-NULL = platform row). Isolated from repository/registry/canonical. | `provider_id SET NULL` (degrade to platform-like); `credential_secret_id RESTRICT` (never delete live secret). |
| `kb_chunk_embeddings` / `kb_embedding_migrations` / `memory_fact_embeddings` (`models/embedding_mappings.py`) | PG→Qdrant point map only; vectors live in Qdrant. | Content side `CASCADE` (chunk/fact/KB delete drops points); model side `RESTRICT` (never delete model with live mappings). |

## Join semantics (all intentional)

- `canonical_id` nullable + `SET NULL`: deleted canonical → child survives, offerings return `[]`.
- `catalog_slug` logical string: no FK (mutable display key, partial-unique target).
- `repository_model_key` logical + snapshot: NULL/stale links serve last-known-good pricing; never cascade on repository deactivate.
- `AIModel.provider_id`: soft-delete + live-provider gate (`api/models/service.py:88-92,114-119`) already hide orphans; hardening to explicit `RESTRICT` is optional codification only.
- `CanonicalModel.canonical_id` FK target is a `Text` UQ, not PK: valid in PG; do not re-key without migration + backfill.

## Runtime resolution (read-only, best-effort, never raises)

`services/model_repository/lookup.py:56-158` (`find_for_model`, `lookup`), `mapping.py:117-148` (`map_one`), `sync.py:200-241,335-426,559-581` (canonicals first, link-only-when-present, fail-closed), `api/repository/service.py:65-124,179-190`, `api/models/service.py:75-220` (snapshot on create, no FK).
