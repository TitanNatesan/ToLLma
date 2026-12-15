# NAMING_AUDIT — ToLLma full-repo naming (consolidated 2026-11-27)

Branch `rust-dev` @ `ea0dd40`. Sources: explore inventory (2894 tracked files), backend/python audit,
rust audit (49-file blast radius), frontend audit, db audit (100 tables, 15 revisions), infra/gateway
ownership analysis, plus prior `docs/quality/architecture/SERVICE_NAMING_AUDIT.md` (file:line detail)
and ADR-14 amendment (canonical set ACCEPTED). Prior audit's full file:line tables are not duplicated
here — this doc is the decision mapping; it points at them for line-level detail.

## 1. Naming convention (ratified)

**Services.** Clear role names, no stage identifiers: `gateway` (Rust edge), `gateway-python-legacy`
(retained Python S1), `provider-runtime` (S2), `platform-workspace` (S3+S4, one image, logical split).
Sidecars `embd/ocr/laya`, data `postgres/valkey/qdrant`, `frontend`, monolith `backend` (retire, never rename).
Env keeps `S2/S3/S4_BASE_URL` names, values become canonical DNS (both S3+S4 vars kept, equal values).
Secrets/config (`INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET`, …) are never renamed.

**Python** (`snake_case` modules, `PascalCase` types, `UPPER_SNAKE` constants — verified zero violations).
Packages are domains, files are roles (`api/<domain>/{router,service,schemas}.py`); no `utils/common/helpers/misc`
at top level; shared leaf code in `<pkg>/common/` with documented import rules. Migration-contract tokens
(`s1/s2/s3/s4`, `internal.py`, `*_BASE_URL`) are frozen vocabulary indexing `docs/migration/` + wire/env.
One service per domain (a second `*_service.py` beside `service.py` is a defect; `internal.py` is reserved
for Stage-2 transport shapes). Deployables are `<role>_app` under `backend/apps/` only.

**Rust** (per Rust API guidelines). Crates are short role nouns, no stage prefixes (`gateway`); modules are
`snake_case` domain nouns with role names (`upstream`, `request_context`; `sse` kept as standard acronym).
Types are `UpperCamelCase` nouns, never bare generics (`ProviderPorts`, `IdempotencyClaim`); contract-mirroring
names stay verbatim with provenance comments. Functions/fields `snake_case`; constants `UPPER_SNAKE` with units.
Wire/env/contract strings change only with dual-read + consumer lockstep. No `unwrap`/`expect` on request paths.

**TypeScript/React.** Kebab-case route dirs with `page.tsx`; reusable components `PascalCase` in `src/components/`,
page-specific colocated under routes (components PascalCase, logic camelCase); one component per file, filename =
export name. Hooks `use<Domain>.ts` matching their service; services `<domain>.ts` lowercase with colocated
`<domain>.test.ts`; exactly one `apiBase()` (`services/api.ts`), satellites import it. Env: `BACKEND_URL`
server-only, `NEXT_PUBLIC_API_URL` browser-only, never synthesize from `window.location`. e2e: one behavior per
title, kebab-case spec files, namespaced testids. No new vendor/acronym names in components.

**Database.** Plural tables, `is_deleted/deleted_at/deleted_by` soft-delete, `uq_*_live` partial uniques,
`metadata` column with Python-side `metadata_` exception only. Physical renames require migration planning
(new table + dual-write + backfill + cutover + drop) — bar is "broken contract or data loss", not style.

**Tests.** Mirror source (`test_<domain>.py`, `<domain>.test.ts`); `<stage>_<scope>/` dirs only for
migration-verification suites; suite-private helpers `_helpers.py`. e2e titles `"<actor> <action> <expected>"`.

## 2. Gateway naming (§4 verdict — evidence in infra cell)

`s1` = responsibility (edge partition), NOT migration stage; but `s1-gateway` conflates role with build era.
Today port 8000 is served by `platform-py` (still mounting S1 routers); `gateway-py:8101` is the shadow endpoint;
Rust serves nothing (not in compose). Canonical set CONFIRMED against ownership:
`gateway` (Rust edge, aspirational today), `gateway-python-legacy` (beats `gateway-legacy`: explicit on the
language axis, greppable), `provider-runtime`, `platform-workspace` (S3≠S4 two-var invariant kept).

## 3. Rename mapping

### 3A. Service waves (approved — Waves 1→2→3 in order; 4 SKIP; 5 deferred to cutover)

| # | Current | Proposed | Location | Reason | Impact | Risk |
|---|---|---|---|---|---|---|
| W1.1 | service `gateway-py` / `tollms-gateway-py` | `gateway-python-legacy` / `tollms-gateway-python-legacy` | compose :56,58 + port keep 8101, cmd unchanged | canonical identity (ADR-14) | compose DNS, docs, e2e exec refs, runbook | MED |
| W1.2 | service `runtime-py` / `tollms-runtime-py` | `provider-runtime` / `tollms-provider-runtime` | compose :82,84, port 8102 | canonical identity | `S2_BASE_URL` defaults → `http://provider-runtime:8000` (×3 blocks) | MED |
| W1.3 | service `platform-py` / `tollms-platform-py` | `platform-workspace` / `tollms-platform-workspace` | compose :108,110, port reuse kept | canonical identity | `S3/S4_BASE_URL` defaults → `http://platform-workspace:8000` (both vars kept) | MED |
| W1.4 | `S2/S3/S4_BASE_URL` values | canonical DNS values (names kept) | compose 9 lines + `.env.example:44-46` + runbook env blocks | values must resolve to new DNS | code reads env, no code change | MED (needs old-DNS network aliases one release) |
| W1.5 | Dockerfile comments, runbook service table/commands/curls, e2e `exec -T platform-py` (3 specs), `.env.example` comments | canonical names | `backend/Dockerfile:34-36`, `MICROSERVICE_DEVELOPMENT.md`, e2e specs, `.env.example` | docs/exec parity with compose | none at runtime | LOW |
| W2.1 | `SERVICE_NAME="s2-provider-runtime"` + health bodies + title `(S2)` | `provider-runtime`, title `ToLLma Provider Runtime` | `runtime_app/main.py:29-31,60,69,75` | canonical identity in wire-visible bodies | contract tests assert bodies → update atomically | LOW-MED |
| W2.2 | `SERVICE_NAME="s1-gateway"` send value + `service_identity="s1-gateway"` default (+ `X-Service-Name/Version`) | `gateway` / `gateway/{version}` | `services/clients/base.py:20-21,42-43`, `s2.py:37,81` | canonical caller identity | S2 callee allowlist must dual-accept first | MED (atomic w/ W2.4) |
| W2.3 | `gateway_app` docstring/title `S1 Gateway…` | `gateway-python-legacy` wording | `gateway_app/main.py:1,89` | display strings | OpenAPI snapshots | LOW |
| W2.4 | `SERVICE_CALLER_PREFIX="s1-"` + `require_service_identity` | accept `gateway` (+ keep `s1-` one release) | `runtime_app/auth.py:19,38-41`, routers invoke/probe, Rust `s2.rs:320,350` mirror | callee dual-accept gate for the flip | tests (`test_invoke_rejects_non_s1_identity`) move atomically | MED |
| W2.5 | fixtures/schema identity literals `s1-gateway/0.1.0` + `starts_with("s1-")` | `gateway/…` | contracts `unified_provider_request.{schema,valid,edge}.json`, `request_context.schema.json:19`, backend contract tests, Rust tests | wire contract parity | both suites green pre/post | LOW-MED |
| W3.1 | dir `rust/s1-gateway/` + crate `s1-gateway` + `use s1_gateway::` (13 files) + `Cargo.lock` | `gateway` | dir, `Cargo.toml:6`, `main.rs:9,54`, `live.rs` ×11, tests imports | stage prefix → role noun | doc commands (`-p s1-gateway`), deep links, full rebuild | MED |
| W3.2 | `mod s2` / `StubS2` / `ReqwestS2` / `classify_s2_error` / `mock_s2` | `upstream` / `StubUpstream` / `ReqwestUpstream` / `classify_upstream_error` / `mock_upstream` | `s2.rs` (+ `live.rs` impl, tests) | role names, not stage numbers | intra-crate only | LOW |
| W3.3 | `SERVICE_IDENTITY` default `s1-gateway/{version}`, `S2/S3/S4_BASE_URL` defaults `http://s2/s3/s4:8000`, `s2/s3/s4` health JSON keys, `x-service-name` send, `s1-gateway listening` | `gateway/…`, canonical DNS, `invoke/broker/catalog` keys (dual-publish old keys one release), `gateway listening` | `config.rs`, `ctx.rs`, `routes.rs:174-185`, `s2.rs:357`, `main.rs:56`, fields `s2/s3/s4` → `invoke/broker/catalog` | canonical runtime identity | env dual-read; health-key consumers; log greps | MED |
| W3.4 | `ctx` / `CtxConfig`, `Ports`, `Claim`, `EvalResult`, `NoRemote`, `Translated`, `idem_fingerprint_parts` | `request_context` / `ContextConfig`, `ProviderPorts`, `IdempotencyClaim`, `GuardrailEval`, `NoRemoteEvaluator`, `TranslatedRequest`, `idempotency_…` | `ctx.rs`, `routes.rs`, `idempotency.rs`, `guardrails.rs`, `translate.rs` | UpperCamel nouns, no bare generics | intra-crate + tests | LOW |
| W3.5 | `breaker.rs:111` `.lock().unwrap()`, `limits.rs:136-139` date `unwrap()`s | `unwrap_or_else(into_inner)` / mirror day-end fallback | request paths | no panic on poisoned mutex (correctness) | behavior identical unless poisoned | LOW |
| W3.6 | `.opencode/rules/rust.md:1` path, docs `cargo run -p s1-gateway` commands | `rust/gateway` | rules + `FINAL_MIGRATION_REPORT.md:40` + audit docs (annotate history) | reference parity | none | LOW |

### 3B. Low-risk non-service renames (approved)

| # | Current | Proposed | Location | Reason | Impact | Risk |
|---|---|---|---|---|---|---|
| L1 | missing `__init__.py` | add empty ×2 | `api/gateway/`, `api/health/` | consistency (all siblings have one) | none | LOW |
| L2 | `backend/src/tollms/apps/` (only drifted `platform_app` copy) | DELETE dir | `src/tollms/apps/**` | duplicate; zero `tollms.apps.*` runtime imports (verified) | single-source `backend/apps/` | LOW |
| L3 | `api/orgs/service.py` compat shim (removal target v0.2) | repoint 3 importers → `api.orgs.common.guards`, delete file | `api/keys/service.py`, `api/orgs/{keys,providers}/service.py` | honor deprecation | same names, new home | LOW |
| L4 | `core/deps.py` vs `core/dependencies.py` duality | move `get_db` → `dependencies.py`; `deps.py` = re-export shim + deprecation note | `core/` | every new reader guesses wrong once | importers keep working via shim | LOW |
| L5 | duplicated `"0.1.0"` | single `__version__` source | `runtime_app/main.py:30`, `clients/base.py` | one version truth | import-safe (apps run with backend/ on path) | LOW |
| L6 | `SileoToaster` | `GlassToaster` (keep re-export alias) | `components/ui/SileoToaster.tsx` | vendor name misreads as design system | 2 importers via barrel | LOW |
| L7 | `useRegistry.ts` | `useProviders.ts` | `hooks/` (~5 importers) | name = provider registry CRUD | import updates | LOW |
| L8 | `useIntelligence.ts` | `useConversationSearch.ts` | `hooks/` | name = search/history, not "intelligence" | import updates | LOW |
| L9 | `Grids.tsx` (CardGrid+StatGrid) | `CardGrid.tsx` (+ StatGrid colocated or split) | `components/ui/` | one component per file | consumers | LOW |
| L10 | `select.tsx`, `legalSeed.ts` casing | `Select.tsx`, `LegalSeed.ts` (via `git mv`) | `components/ui/`, `components/trust/` | PascalCase convention | case-only; CI/macOS path check | LOW |
| L11 | `apiBase()` ×6 copies | single export from `services/api.ts` (`apiUrl()` exists :71) | 5 satellite services | copies drift | import swap; keep `window.location` ban comment | LOW |
| L12 | `s1-integration.spec.ts` | `provider-integration.spec.ts` (+ document `§1` or drop skips) | `e2e/` | `s1` reads as gateway stage | spec rename | LOW |
| L13 | `tests/chat-ux.spec.ts` outside `e2e/` | move under `e2e/` (check `testDir` first) | `frontend/tests/` | structural: all specs in one place | config check | LOW |
| L14 | `reliability.test.ts` (tests `api.ts` fns, no `reliability.ts`) | `api.reliability.test.ts` | `services/` | name = what it tests | none | LOW |
| L15 | `Sidebar` double re-export (`ui/Sidebar` + `app/components/Sidebar` → `LeftSidebar` alias) | keep one alias path (`@/components/Sidebar/Sidebar`), delete `LeftSidebar` alias | 2 one-line files, ~8 importers | zero behavioral need | import updates | LOW |
| L16 | `StatusCard` (single consumer `health/page.tsx`) | `HealthStatusCard` (or delete after migrating page to `StatGrid`) | `components/` | generic name, dead-ish | 1 consumer | LOW |
| L17 | `platform-qa.spec.ts` mega-titles | split per behavior | e2e titles only | failure tells you what broke | titles only | LOW |

### 3C. High-risk — BLOCKED or DEFERRED (do not rename; details in cell reports)

- DB tables/columns/indexes/migrations: ALL verdicts KEEP/MUST-NOT/DEFERRED (db audit §5). `models`→`registered_models`,
  `model_repository` pluralization, `security_audit`/`purge_audit_log` (legal evidence), `kb_*` set, DSR frozen names,
  Alembic slugs (history — rewriting revision IDs breaks every deployed `alembic_version`).
- Public API routes + `/internal/v1/*` + health paths: carry no service identity — MUST NOT RENAME.
- Secrets/config names: NEVER rename (dual-read window required).
- `backend` monolith, sidecars, `postgres/valkey/qdrant/frontend`: preserve.
- `backend/apps/*_app` dirs, `services/clients/s*` modules, `SERVICE_NAME` value excluded from dir renames (contract vocabulary — values change per W2.2, paths don't).
- Domain vocabulary: `api/gateway/*`, `api/public_gateway/*`, `services/gateway/*`, `gateway_supported`, `orgs/common/`,
  `CacheManager`/`GenerationManager`, `useChatKeys`, `c/` route, `chatKeyStore`, stage enums — KEEP.
- Historical migration reports: annotate, don't rewrite. CI: no-op. `Shell` vs `AppShell`: document split via comment (no rename, MED touch on layout tree).
- `keys/`+`providers/` three-way service split + `GenerationManager` two-role split: structural refactors on hot paths —
  DEFERRED to dedicated changes (recorded, not forgotten).
- Wave 4 env versioning: SKIP default. Wave 5 frontend/backend cutover items: DEFERRED to traffic cutover.

## 4. Compatibility and rollback

- Waves land in order 1→2→3, each atomic (compose+env+docs+tests in one commit where they intersect), validated
  per §7 gates before the next starts. Wave 1 rollback: `git revert` + old DNS aliases (kept one release).
- Wire values (W2.2/W2.4/W2.5/W3.3): callee dual-accept deployed first (accept `s1-` + `gateway`), then sender flip,
  then legacy-accept removal. Stage-1 HTTP branches are unreachable in dev (no base URLs set) and Rust serves
  nothing in prod — the transition window is test-enforced, not traffic-enforced.
- Health JSON keys: dual-publish old+new one release. Log strings: keep old string greppable one release.
- Public routes, DB, secrets: untouched — no migration path needed.
