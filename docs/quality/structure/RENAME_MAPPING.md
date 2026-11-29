# RENAME_MAPPING — this mission only (service waves: docs/quality/naming/RENAME_TRACKER.md)

| Old | New | Location | Reason |
|---|---|---|---|
| (missing) `__init__.py` ×4 | added | `api/{conversations,models,providers,repository}/` | L1 consistency |
| `api/orgs/service.py` facade | deleted; importers → `common.guards`/`common.audit` | `api/orgs/` + 2 importers (prior mission; verified zero dangling this mission) | deprecation honored |
| `core/deps.py` implementation | re-export shim → `core/dependencies.py` | `core/` | single `get_db` home |
| `"0.1.0"` literals ×2 | `tollms.__version__` | `runtime_app/main.py:30`, `clients/base.py:21` | single version truth |
| `NotificationRead` (inline) | `api/notifications/schemas.py` | notifications | trio convention |
| analytics split (undocumented) | router docstrings | `api/analytics*` | B2, docs-only |
| "(Stage 1…)" wording | deployment-factual | `gateway_app/main.py` | B3 |
| `s1-stubbed-*.png` | `gateway-stubbed-*` | `e2e/provider-integration.spec.ts` ×6 | B4 |
| formatters ×N | `src/lib/format.ts` (+ admin re-export shim) | frontend 4 importers | N2 |
| local apiBase + window.location synth | `apiUrl` import | `complianceApi.ts` | N3 (bug) |
| local apiBase + stale comment | shared origin + correct note | `useAdminHealthStream.ts` | N4 |
| `SileoToaster` / `useRegistry` / `useIntelligence` / `Grids` / lowercase files / satellites apiBase / Sidebar alias / StatusCard | per naming/NAMING_FINAL_REPORT.md | frontend (prior mission; verified held) | — |
| `backend.md` / `rust.md` | `fastapi-backend.md` / `axum-backend.md` | `.opencode/rules/` (git mv, history tracked) | P1–P2 |
| root AGENTS.md (implementing orchestrator) | strict orchestrator-only | root | P3 |

Compatibility: no public routes, DB, secrets, env names, or wire shapes touched by any mapping row.
