# STRUCTURE_NAMING_AUDIT — delta audit (this mission; builds on naming/NAMING_AUDIT.md)

Branch `rust-dev`. The prior naming mission (waves 1–3 + L-series, report `docs/quality/naming/NAMING_FINAL_REPORT.md`)
is taken as settled baseline. This audit verifies it holds and records only deltas.

## 1. Prior-rename verification — 10/10 PASS, zero regressions
Spot-checks (explore cell): `rust/gateway` crate+dir, canonical compose services (old names only as intentional
DNS aliases), `backend/src/tollms/apps/` deleted, canonical Python identity (zero `s2-provider-runtime` anywhere),
L-frontend items present with old names absent, dual-accept compat set intact, W3.5 hardenings hold, env canonical,
kept-by-design items uneroded. Full table in the explore cell report (session 2026-11-29).

## 2. New findings (all closed this mission)
| ID | Location | Disposition |
|---|---|---|
| B1 | `api/{conversations,models,providers,repository}/` missing `__init__.py` | RENAMED (added ×4) |
| B2 | `api/analytics` vs `api/analytics_api` undocumented split | DOCUMENTED (router docstrings; merge deferred) |
| B3 | gateway_app "(Stage 1…)" forward references | REWORDED (deployment-factual) |
| B4 | `s1-stubbed-*.png` screenshot paths | RENAMED (`gateway-stubbed-*`) |
| B5 | prompt_logging split files | ACCEPTED_EXCEPTION (files-are-roles tolerates; no churn without touching change) |
| B6 | notifications inline model | RENAMED (extracted `schemas.py`) |
| N2 | formatter triplication | RENAMED (`src/lib/format.ts`; non-identical copies kept with reasons) |
| N3 | `complianceApi` window.location host synthesis | FIXED (shared `apiUrl`; grep-verified clean) |
| N4 | stale apiBase comment + local resolver | FIXED (shared origin wired) |
| N6 | testid convention undocumented | DOCUMENTED (helpers.ts:1) |
| N1/N5/N7/N8 | cross-route sharing, hook asymmetry, live-spec grouping, barrel gaps | DOCUMENTED as rules/exceptions, no code change |

## 3. Sweep verdicts (legitimate, not findings)
- `s1-gateway` literal: only intentional log alias, legacy test pin, append-only memory, annotate-only docs.
- `STAGE1-SEAM` / "(Stage 1…)" in internal docstrings: cutover-seam vocabulary indexing the migration plan.
- Migration dir names, Alembic slug, `s1_*`/`s2_contract` test dirs, stage enums, `vault:s3-cred`: frozen contract/history vocabulary.
- Domain vocabulary (`services/gateway/`, `api/gateway/`, `clients/s*`, `orgs/common/`, managers, `useChatKeys`, `c/` route,
  `chatKeyStore`), `setLeftSidebar` store field, `sileo` vendor import, `metadata_` exception: KEEP.

## 4. Convention (ratified; see naming/NAMING_AUDIT.md §1 for service/Python/Rust/TS/DB/test rules)
Additions this mission: no new top-level `utils/common`; shared leaf code documents its rule; one `apiBase()` origin;
`testId` prop vs `data-testid` DOM; live specs group by prefix convention (no renames now); barrel gaps filled when touched.
