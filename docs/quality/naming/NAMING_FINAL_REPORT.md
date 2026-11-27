# NAMING_FINAL_REPORT — ToLLma full-repo naming mission (2026-11-27)

Branch `rust-dev`. Baseline `org` read-only, never touched. No pushes. No destructive operations.

## Final naming convention
Services: `gateway` (Rust edge), `gateway-python-legacy` (retained Python S1), `provider-runtime` (S2),
`platform-workspace` (S3+S4, one image, logical split; both `S3/S4_BASE_URL` vars kept with equal values).
Sidecars/data/frontend/monolith unchanged. Env keeps `S2/S3/S4_BASE_URL` names (values canonical);
secrets never renamed. Python: snake_case/PascalCase/UPPER_SNAKE, domain packages + role files, contract
tokens frozen. Rust: role nouns (`gateway`, `upstream`, `request_context`), UpperCamel types, wire/env changes
dual-read only, no unwrap on request paths. TypeScript: kebab routes, PascalCase components, `use<Domain>`
hooks, `<domain>.ts` services, one `apiBase()`, namespaced testids. DB: plural tables, soft-delete +
`uq_*_live`; no physical renames (bar = broken contract or data loss).

## Old → new mapping (landed)
- Compose: `gateway-py`→`gateway-python-legacy`, `runtime-py`→`provider-runtime`, `platform-py`→`platform-workspace`
  (ports kept; old-DNS aliases one release); env values → canonical DNS; Dockerfile comments; runbook; 3 e2e exec refs.
- Python: `SERVICE_NAME` `s2-provider-runtime`→`provider-runtime`, `s1-gateway`→`gateway` (send value + envelope default);
  gateway_app display wording; callee dual-accept (`s1-` + `gateway`, evil still 403); fixtures + schema examples/descriptions
  → `gateway/…`; `request_context` pattern widened dual-accept (behavior-verified).
- Rust: `rust/s1-gateway`→`rust/gateway`, crate `s1-gateway`→`gateway`, `use gateway::` everywhere, `mod s2`→`upstream`
  (+ Stub/Reqwest/classify/mock renames), `ctx`→`request_context`, type renames (ProviderPorts, IdempotencyClaim,
  GuardrailEval, NoRemoteEvaluator, TranslatedRequest), identity default `gateway/{version}`, canonical URL defaults,
  health keys dual-published (`invoke/broker/catalog` + legacy `s2/s3/s4`), log alias line kept one release,
  2 request-path `unwrap` hardenings, rules path + runnable doc commands.
- L-series: `api/gateway|health/__init__.py`, deleted drifted `src/tollms/apps/` + `api/orgs/service.py` facade
  (importers repointed to `common.guards`/`common.audit`, zero dangling), `deps`→shim over `dependencies`,
  single `__version__`; frontend (GlassToaster, useProviders, useConversationSearch, CardGrid/StatGrid, Select,
  LegalSeed, apiBase dedupe, Sidebar alias, HealthStatusCard, Shell/AppShell comments); e2e (provider-integration
  rename, chat-ux move, api.reliability.test.ts, per-behavior titles); stale test-name + schema wording + report
  command line fixed. `useIntelligenceMutations` export name KEPT by decision.

## Files changed
- Commits: `f9156f3` (wave-1), `d15b753` (wave-2), `bff3dfe` (wave-3), `18b5755` (L-series), plus this report's commit.
  Full file lists in `git show --stat` per commit. All Rust dir moves detected as git renames (R).
- Unmodified by policy: public API routes, `/internal/v1/*`, health paths, DB tables/columns/migrations, secrets,
  sidecars, `backend` monolith, `apps/*_app` dirs, `services/clients/s*` modules, domain vocabulary, historical prose.

## Compatibility
- Dual-accept callee (Python `auth.py` + Rust `s2.rs` semantics) deployed with sender flip in the same atomic wave;
  Stage-1 HTTP unreachable in dev and Rust serves nothing in prod, so the window is test-enforced.
- Health keys + log line dual-published one release; old compose DNS aliased one release; schema pattern accepts both.
- Removal order: legacy-accept → log alias → health legacy keys → DNS aliases (each its own future commit).

## Test results
- Wave 1: `compose config` exit 0; 3 services healthy; DNS new+old resolve same IP; e2e catalog proof 2 passed.
- Wave 2: 68 passed + 5 env-docs fails (container lacks `docs/` mount; green on host — staged mount note, tests already mount-agnostic).
- Wave 3: cargo test 87/87, clippy 0 warnings, fmt clean (1 Wave-2-induced failure fixed in-wave).
- L-series: backend import checks ok; frontend tsc + lint clean, 542 vitest green; L-regression 139 passed + same 7 env-docs fails.
- Review: 4/4 rename commits APPROVED (no HIGH/MED findings); follow-up review notes all closed or documented.
- Full-repo stale-reference sweep: zero unexplained hits (intentional-compat + historical + by-design items classified below).

## Remaining exceptions (explained, not unresolved)
- Intentional compat (remove per order above): compose DNS aliases, `s1-` callee accept, health legacy keys, log alias line, legacy-accept test pin.
- Historical evidence (annotate-only): migration reports/prose, baseline, discovery, prior acceptance report, ADR-14 original text, defect register history.
- Kept by design: `S2/S3/S4_BASE_URL`, `RUNTIME_PORT`/`GATEWAY_PORT`, secrets, `setLeftSidebar` store field, `sileo` vendor import,
  domain vocabulary (`api/gateway/*`, `clients/s*`, `orgs/common/`, managers), stage-named test dirs, Alembic slugs (history),
  `Shell` vs `AppShell` (documented), `useIntelligenceMutations` export, `keys/`+`providers/` split + `GenerationManager`
  split (deferred structural refactors), Wave 4 SKIP, Wave 5 cutover-gated items.

## Final commit SHA
- See `git log --oneline -1` (this report's commit on `rust-dev`).
