# RENAME_TRACKER — structure mission (this mission's items; prior waves: docs/quality/naming/RENAME_TRACKER.md)

Statuses: DISCOVERED | VERIFIED | IN_PROGRESS | RENAMED | TESTING | VERIFIED | BLOCKED | ACCEPTED_EXCEPTION.

| ID | Old → New | Location | Owner | Status |
|---|---|---|---|---|
| B1 | — → `__init__.py` ×4 | api/{conversations,models,providers,repository}/ | backend | VERIFIED |
| B2 | undocumented split → docstrings | api/analytics/ vs api/analytics_api/ routers | backend | APPROVED (docs-only) |
| B3 | "(Stage 1: Python; Rust arrives in Stage 2)" → deployment-factual | apps/gateway_app/main.py:1,89 | backend | VERIFIED |
| B4 | `s1-stubbed-*.png` → `gateway-stubbed-*` | e2e/provider-integration.spec.ts paths | tester | VERIFIED |
| B5 | prompt_logging split files | api/prompt_logging/ | — | ACCEPTED_EXCEPTION (files-are-roles tolerates; no churn without touching change) |
| B6 | inline models? → schemas.py | api/notifications/ | backend | APPROVED (check-then-act) |
| N2 | formatters → `src/lib/format.ts` | analytics/admin/api-keys/lib | frontend | VERIFIED |
| N3 | local apiBase + window.location synth → `apiUrl` import | complianceApi.ts | frontend | APPROVED (bug fix) |
| N4 | stale comment → share helper / fix comment | useAdminHealthStream.ts | frontend | VERIFIED |
| N6 | testid convention → one-line doc | e2e/helpers.ts comment | tester | VERIFIED |
| N1/N5/N7/N8 | rule documentation, no code change | audit text only | — | ACCEPTED_EXCEPTION (deferred refactors) |
| P1 | backend.md → fastapi-backend.md (+expansion) | .opencode/rules/ | general | VERIFIED |
| P2 | rust.md → axum-backend.md (+expansion) | .opencode/rules/ | general | VERIFIED |
| P3 | orchestrator-only AGENTS.md | root | general | VERIFIED |
| P4 | workflow/commands invoker scoping | .opencode/{rules,commands}/ | general | VERIFIED |
| P5 | Graphify refresh + usage docs | graphify-out/, docs/quality/agents/ | general | VERIFIED |
