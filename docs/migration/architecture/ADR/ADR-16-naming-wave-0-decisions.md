# ADR-16 — Naming Wave-0 close-out decisions (gateway rename, legacy env drop, alias timetable)

Status: ACCEPTED (2026-12-13; Wave-0 decision record).

Supersedes the ADR-14 env-var/module-dir policies
(`docs/migration/architecture/ADR/ADR-14.md:19-24`),
the audit W-CI no-op line
(`docs/quality/architecture/SERVICE_NAMING_AUDIT.md:115`), and the
ADDENDUM S2/S3/S4-kept line
(`docs/quality/naming/ADDENDUM-clients-rename.md:21`) — none of
those texts are edited, per history-freeze (audit D-doc2,
`docs/quality/architecture/SERVICE_NAMING_AUDIT.md:98`). ADR-15 owns the
env-name rename (canonical-first compat);
this ADR owns only the legacy-var removal step.

## Context

Naming-mission waves (this ADR's subject) are
`docs/quality/naming/RENAME_TRACKER.md:16-24`: Waves 1–3 VERIFIED
(`:19-21`), Wave 4 SKIP (`:22`), Wave 5 DEFERRED (`:23-24`), per wave
definitions `docs/quality/architecture/SERVICE_NAMING_AUDIT.md:119-124`
and ADR-14 wave order
`docs/migration/architecture/ADR/ADR-14.md:28-33`. This is distinct from
the structure-mission tracker
(`docs/quality/structure/RENAME_TRACKER.md`, B1–B6/N2–N4/P1–P5 rows) —
its B1 (`__init__.py`, `:7`) is unrelated to the B1 below.
Waves 1–3 landed VERIFIED
(`docs/quality/naming/NAMING_FINAL_REPORT.md:15-24,45-48`); the tree has
since moved past the audit snapshots: the Rust crate/dir are already
`gateway`/`rust/gateway`, the `s*.py` clients are gone, and CI names
canonical services. Intentional-compat removals remain pending, each its
own future commit
(`docs/quality/naming/NAMING_FINAL_REPORT.md:43,53-54`: legacy-accept →
log alias → health legacy keys → DNS aliases).

## Decisions

(a) Rust compose service name: `gateway` (audit-canonical) — rename
from `gateway-rs` in Wave 1. `docker-compose.yml:157` still defines
service `gateway-rs` (`:160` `tollms-gateway-rs`, comments `:7`,`:148-156`);
no bare `gateway` service exists (grep `^  gateway:` on
`docker-compose.yml` → no match), so no collision. Crate/dir already
canonical (`rust/gateway/Cargo.toml:6` `name = "gateway"`;
`rust/gateway/src/config.rs:296` default `gateway/{version}`;
`rust/gateway/src/main.rs:228` `"gateway listening"`). Python
`gateway-python-legacy` keeps its name until Python B1 edge retirement
(`docker-compose.yml:111-113`; B1 = REQ-P3-04
`docs/architecture/09_ARCHITECTURE_TRANSFORMATION_REQUIREMENTS.md:62`:
`api/public_gateway/*` + gateway `:8101` — NOT the structure-tracker B1
row).

(b) Legacy `S2/S3/S4_BASE_URL`: dropped for the known partitions.
Zero hits in `backend/src` (grep), `rust` (grep),
`docker-compose.yml` (grep — 12 canonical-only hits at
`:125-127,:174-176,:208,:212-213,:250`), and `.env.example` (grep —
canonical-only `:74-101`, prefer-commented `:96-101`). `.env` is local-only
(gitignored, `.gitignore:7`) and not versioned evidence; the local copy
sets neither legacy nor canonical inter-service vars. Code is
canonical-only for known partitions:
`backend/src/tollms/core/config.py:137-150` (`AliasChoices` with
canonical + shared alias, no legacy),
`backend/src/tollms/services/clients/transport.py:79-83`
(`_BASE_URL_ENV` canonical tuples). The generic unknown-service fallback
at `backend/src/tollms/services/clients/transport.py:96`
(`_BASE_URL_ENV.get(service, (f"{service.upper()}_BASE_URL",))`) remains;
it never resolves `S2/S3/S4` (those keys hit the canonical tuples first)
— full deletion of the fallback branch is deferred. No operator sets
legacy names in dev; no fallback re-add. Compat discharge: ADR-15 owns
the rename
(`docs/migration/architecture/ADR/ADR-15-s4-base-url-rename.md:20-35`
canonical-first, `:43-45` one-release + announced in `.env.example`);
announcement = `.env.example:96-101` canonical block. No dated
release tag exists in-tree, so this ADR records the waiver: removal
evidenced above, announced via that block.

(c) `services/clients/s*.py` → `platform.py`/`workspace.py`/
`provider_runtime.py`: supersession DONE.
`backend/src/tollms/services/clients/{platform,workspace,provider_runtime,transport}.py`
exist, `backend/src/tollms/services/clients/__init__.py:22` imports the
new names, glob `s*.py` in that dir → no files. Executed via `git mv` per
`docs/quality/naming/ADDENDUM-clients-rename.md:8-11`;
transport routing keys are now canonical too
(`backend/src/tollms/services/clients/transport.py:79-83`),
superseding the addendum's kept-keys note (`:21-23`, annotate-only).

(d) CI-canonical: CONFIRMED (not stale). `.github/workflows/ci.yml` uses canonical
names (`:40-45` `rust-gateway` job, `:45` `working-directory:
rust/gateway`; `:59` cache key `rust/gateway/Cargo.lock`; `:125`
build `platform-workspace`, `:130` pytest via `platform-workspace`,
`:132` alembic check). Re-verified at HEAD: `.github/workflows/deploy-pages.yml`
(landing-only static export) and `.github/workflows/trust-security.yml`
(gitleaks/semgrep/osv/trivy/license, no compose/cargo/pytest/service refs)
still reference no services — audit W-CI
(`docs/quality/architecture/SERVICE_NAMING_AUDIT.md:115`, "neither references compose
services") still holds, and the new canonical jobs follow its guidance
("new jobs must use canonical names from birth"). Annotate, don't rewrite.

(e) Alias + dual-accept timetable. DNS aliases
`[gateway-py]`/`[runtime-py]`/`[platform-py]` KEPT until Python B1 edge
retirement (REQ-P3-04 above), then dropped with the Python services
(`docker-compose.yml:138,:226,:267`). Wave 2 DEPLOYED callee dual-accept
(VERIFIED per `docs/quality/naming/RENAME_TRACKER.md:20` and
`docs/quality/naming/NAMING_FINAL_REPORT.md:40-42`); legacy-accept
removal is a post-Wave-2 future commit per the removal order (`:43`),
gated on no-live-sender evidence: production paths send canonical
identities only
(`backend/src/tollms/services/clients/transport.py:36,120`
`SERVICE_NAME = "gateway"` → `X-Service-Name`;
`backend/src/tollms/services/clients/provider_runtime.py:37` envelope default
`"gateway"`; `rust/gateway/src/config.rs:296`;
`rust/gateway/tests/differential.rs:38`
`starts_with("gateway")`), while `s1-*` appears only on callee
dual-accept paths
(`backend/src/tollms/api/keys/internal.py:235-236`
`MINT_CALLER_PREFIXES`/`CREDENTIAL_CALLER_PREFIXES`;
`backend/apps/runtime_app/auth.py:13-14,17-20`) and in test/docs pins
(`backend/tests/runtime_contract/test_invoke_contract.py:200-201`;
`backend/tests/test_internal_auth_gates.py:577-584`;
`backend/tests/s1_verify_contracts/test_contract_internal_routes.py:296,299`).
Whole-`backend/src` `s1-` grep confirms no non-test sender defaults
outside those callee gates.

## Wave status

- Wave 4 (env versioning): SKIP per audit
  (`docs/quality/architecture/SERVICE_NAMING_AUDIT.md:123`,
  `docs/quality/naming/RENAME_TRACKER.md:22`,
  `docs/quality/naming/NAMING_FINAL_REPORT.md:56`) — superseded by the
  ADR-15 canonical-first rename; the legacy-var removal step is evidenced
  in (b) above.
- Remaining physical rename (`gateway-rs`→`gateway` compose service
  + Python B1 retirement): CUTOVER-GATED on local B1 retirement, not
  prod. Wave-1 scope `gateway-rs` references (rename in that wave;
  quality/history prose explicitly deferred, annotate-only): in-scope
  `docker-compose.yml:157` service block (`:160` container, `:165`
  `RUST_GATEWAY_PORT`, `:174-176` hardcoded canonical URLs, comments
  `:7,:148-156`), `.env.example:56-60` (`RUST_GATEWAY_PORT` + comment
  naming `gateway-rs`), `scripts/dev.sh:3` (generic `up --build`, no
  service name — no change); runbook/prose ships in-wave
  (`README.md:105`, `docs/deployment/OPERATIONS_RUNBOOK.md`,
  `docs/deployment/PRODUCTION_DEPLOYMENT.md`,
  `docs/deployment/ENVIRONMENT_CONFIGURATION.md`,
  `rust/gateway/Dockerfile:3` comment,
  `rust/gateway/src/config.rs:259` comment — cite by symbol, lines drift);
  test pin (proves shadow isolation, not renamed)
  `backend/tests/test_shadow_isolation.py:31-34`; zero `gateway-rs` hits
  in `frontend/src` (verified). Deferred: `docs/quality/*` shadow/rollback
  evidence (`ROLLBACK_RUNBOOK.md`, `SHADOW_TEST_ISOLATION.md`,
  `RUST_GATEWAY_MIGRATION_*`, `METRICS_TRACING_PLAN.md`) + `.opencode/memory.md`.
- Discovery/audit docs mentioning legacy names (e.g.
  `docs/quality/discovery/backend-COMPLETE_MODULE_INVENTORY.md`,
  `docs/quality/discovery/backend-DEPENDENCY_AND_INTEGRATION_INVENTORY.md`,
  `docs/quality/defects/DEFECT_REGISTER.md`,
  `docs/quality/naming/NAMING_FINAL_REPORT.md`) are
  historical evidence — annotate, don't rewrite.
