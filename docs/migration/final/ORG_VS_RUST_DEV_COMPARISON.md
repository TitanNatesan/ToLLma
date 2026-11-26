# ORG vs RUST-DEV Comparison — FINAL-02

Date: 2026-11-26. Method: read-only diff `org` → `rust-dev` (worktree `/tmp/org_ro`, removed afterwards). No checkout of `org`, no modification of `org`.

## Branch SHAs

| Branch | SHA | Subject |
|---|---|---|
| `org` | `54956e3f518704b7a2a08497d526a7bf888ba756` | Update Docker requirements and guidance; add engagement distribution and leaderboard files |
| `rust-dev` | `0305187c5d21bbe75965043ee3b979c73916d454` | feat(stage-2): Rust S1 review + live-integration fixes (85/85 green) |

`rust-dev` is a direct descendant of `org` (GIT-01/GIT-02: `org` unmodified).

## Commit list (`git log --oneline org..rust-dev`, 9 commits)

1. `04d1cfd` docs(audit): backend architecture audit and polyglot decomposition assessment
2. `844c240` docs(migration): stage 0 baseline, feature inventory, requirement tracker
3. `0052d97` docs(migration): S1-01 inter-service contracts, schemas, fixtures, ADR-01..14
4. `faf3d39` feat(stage-1): python microservice decomposition (S1/S2/S3+S4 + contracts wiring)
5. `2bc53e6` feat(stage-1): ledger outbox + settle/refund once-semantics; compose topology
6. `9fb5480` feat(stage-1): ADR-11 credential broker (mint + single-use redeem)
7. `01f0a75` docs(stage-1): gate PASS — completion report, head-pin update, tracker
8. `477cef6` feat(stage-2): Rust S1 gateway (ports, not clients)
9. `0305187` feat(stage-2): Rust S1 review + live-integration fixes (85/85 green)

## File-level diffstat by area (`git diff --stat org rust-dev`: 140 files, +23597/−86)

| Area | Files | Net effect |
|---|---|---|
| New Python deployables (`backend/apps/`: gateway_app, runtime_app+routers, platform_app) | 10 | +750 lines approx; 19 + 347 public paths, OpenAPI parity verified |
| Additive internal routers (`backend/src/tollms/api/*/internal.py`: budgets, conversations, evals, keys, providers, repository, request_logs) | 7 new | +1642 lines; all under `/internal/v1`, additive-only |
| Same-process seam edits (`api/gateway/service.py`, `api/public_gateway/service.py`, `services/generation.py` PersistPort, `services/gateway/key_policy.py` via s3 client, `services/budgets/pools.py` +`spend_snapshot_micros`) | 5 modified | +~300/−34; delegation to `services/clients/*`, no public-route changes |
| HTTP clients (`backend/src/tollms/services/clients/`: base, s2, s3, s4) | 4 new | contract-shaped clients with same-process fallback |
| Outbox (`models/outbox.py`, `services/outbox/append.py`, `services/outbox/relay.py`, migration `1cc5e1d21232`) | 4 new | one new table, Valkey Streams relay (undeployed sidecar) |
| Credential broker (`apps/runtime_app/credentials.py`, mint in `keys/internal.py`) | 2 | ADR-11 single-use 60s refs; HTTP redeem route staged (CUTOVER) |
| New tests (`s2_contract/`, `s1_boundary/`, `s1_outbox/`) + 1-line head-pin update in `test_guardrails_engines.py` | 12 | +58 tests, all passing; only assertion change is the migration-intended pin |
| `rust/s1-gateway/` (src 17 modules, tests 5 files + 6 vectors, Cargo.toml + Cargo.lock) | ~30 | additive; Python tree untouched by Rust |
| Compose (`docker-compose.yml` +3 services, `backend/Dockerfile` bakes `apps/`, `.env.example` +2 vars, `.gitignore` rust target) | 4 modified | additive; default CMD still monolith |
| Docs (`docs/architecture/audit/`, `docs/migration/`, `docs/development/MICROSERVICE_DEVELOPMENT.md`) | ~60 | audits, contracts (15 schemas/10 fixtures), ADRs, gate reports |

Untouched: `frontend/` (empty diff), `backend/src/tollms/core/` (empty diff), all public `router.py` files (only `internal.py` added, only two `service.py` seamed).

## Dependency changes

- **Python deps: UNCHANGED.** Proved: `git diff org rust-dev -- backend/pyproject.toml backend/uv.lock` → empty output (exit 0, zero lines). No package added/removed/pinned.
- **Rust deps: ADDITIVE** (new tree, no Python impact). `rust/s1-gateway/Cargo.toml` pins exact versions (`=`): tokio 1.54.1, axum 0.8.9, tower 0.5.3, reqwest 0.12.28 (rustls-tls, no default features), serde 1.0.229 + serde_json, rust_decimal 1.43.0, redis 0.27.6 (tokio-comp), jsonwebtoken 9.3.1, anyhow, tracing + tracing-subscriber (env-filter, json), uuid (v4, serde), regex, sha2, chrono (serde), futures, async-stream, async-trait. `Cargo.lock` (2371 lines) committed — reproducible builds.

## Config / env changes (additions only)

`git diff org rust-dev -- .env.example`: +5 lines — `GATEWAY_PORT=8101`, `RUNTIME_PORT=8102` (platform-py intentionally reuses `BACKEND_PORT` so the frontend needs no URL change at cutover). No existing var changed or removed.

## Deployment changes

- `backend/Dockerfile`: `PYTHONPATH=/app/src` → `/app:/app/src` + `COPY apps/` (one added layer); default CMD still `tollms.main:app` monolith.
- `docker-compose.yml`: +82 lines — `gateway-py` (8101), `runtime-py` (8102), `platform-py` (8000, same image, command override). Defined but **not started** (cutover at S1-08); no change to `backend`, `postgres`, `valkey`, `qdrant`, sidecars.
- Rust binary: not containerized, not deployed; traffic cutover NOT executed (no live provider keys).

## Verdict

`rust-dev` = `org` + additive seams/routers/apps + one additive table + additive Rust tree + additive deploy config. Zero modifications to public routes, core, frontend, or Python dependencies. Full detail per axis in the six companion reports.
