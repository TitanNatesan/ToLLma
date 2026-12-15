# Deployment Readiness and Release Policy

## Status: NOT AUTHORIZED for production

No production deployment target exists in this repository. Docker Compose is the only deployment mechanism and is **dev-grade**: all published host ports are loopback-bound, there is no TLS termination/reverse proxy, no production image build/target, no staging/production compose overlay, no external secret store, no centralized logging/metrics collector, and no automated backup schedule. **Production cutover is not authorized**; local verification and local Rust-edge live operation are not production approval.

## What exists today (local/dev stack)

- 13 compose services with fixed ports, three networks, healthchecks, resource caps, persistent named volumes; one-shot `migrate` service (`alembic upgrade heads`).
- Rust `gateway` (`:8101`) live local edge for chat-first `/v1/*`; `gateway-python-legacy` (`:8103`) fallback/full Python edge; `provider-runtime` (`:8102`); `platform-workspace` (`:8000`); internal ML sidecars; `frontend` dev server (`:3000`).
- Fail-closed boot gates for prod posture (`ENVIRONMENT=prod*`): `SECRET_KEY`/`JWT_SECRET`/`INTERNAL_SERVICE_TOKEN`/`SERVICE_JWT_SECRET` validation, `DEBUG=false`, Rust gateway downstream readiness gate.
- Manual QA remediation 2026-12-15: all 11 `DEF-QA` defects resolved and re-tested; evidence archived under `docs/archive/quality/manual-qa/`.

## Required before any production deployment (unimplemented)

| Area | Requirement |
|---|---|
| Images | Production Dockerfiles/targets: no dev dependency group, no `--reload`/dev server, non-root users for embd/ocr/backend/frontend, digest-pinned base images, registry/retention policy |
| Network/edge | TLS termination + reverse proxy (HTTP/2 as needed) in front of loopback/private apps; `TRUSTED_PROXIES` configured; `BACKEND_CORS_ORIGINS` and `NEXT_PUBLIC_API_URL` production domains; no loopback-only assumption exposed directly |
| Secrets | External secret store or root-owned 0600 env outside repo; per-service secret scoping; rotation schedule; KEK rotation approval gates signed (currently frozen on v1) |
| Environment | `ENVIRONMENT=prod`/`prod*`, `DEBUG=false`; unique random `SECRET_KEY`, `JWT_SECRET`, `INTERNAL_SERVICE_TOKEN` (32-byte hex), `SERVICE_JWT_SECRET` (distinct); real OAuth/SMTP/provider credentials as needed |
| Database | Single Alembic head + `alembic check` green; backup strategy implemented/encrypted/off-host; restore drill performed and logged; migration downgrade tested |
| Readiness gate | Ratified readiness gate definition and signed evidence (historical checklist gates partially stale; service probes exist); cutover approval from owner |
| Observability | Collector/log aggregation/metrics/dashboards/alerting (none shipped); health probe monitoring; retention policies for logs |
| Backups | Automated PostgreSQL (and Qdrant/storage) backup schedule, encryption, retention, documented restore drill (RTO/RPO unratified) |
| Capacity/perf | Load/latency benchmark against target hardware/deployment; resource sizing beyond compose backstops; multi-replica policy decision (schedulers/relay currently single-active; locks not leader election) |
| Security review | Production release checklist (`docs/security/devsecops/RELEASE_CHECKLIST.md`): trust-security workflow green (gitleaks/semgrep/osv/trivy/license), SBOM/third-party notices regenerated, license policy check, outstanding findings disposition, threat model/accepted risks re-confirmed |
| Cutover/rollback | Cutover checklist execution and rollback rehearsal; Rust edge vs Python fallback cutover authorization; credential broker hardening (mTLS/caller checks before external exposure) |

## Environment model reality

- `ENVIRONMENT` values `local`, `dev`, `test`, `staging`, `prod`, `production` (or `prod*`) are accepted; only `prod*` changes security posture gates/headers. "Staging" exists only as a restore-target naming in backup procedures, not a deployed environment.
- No compose overlay exists for prod/staging; compose comments state production cutover not authorized.

## Release/security gates in repo

- CI (`.github/workflows/ci.yml`): compose config with placeholder `.env`, Rust gateway (`cargo test --locked`, clippy `-D warnings`, `cargo fmt --check`), frontend (`tsc --noEmit`, lint, vitest), backend pytest + `alembic check` via compose against Postgres/Valkey (qdrant/embd/ocr/laya intentionally not started; live tests skip).
- Trust/security workflow (`.github/workflows/trust-security.yml`, policy in `docs/security/devsecops/PIPELINE.md`): gitleaks (blocking), semgrep (non-blocking first cycle/SARIF), OSV (blocking HIGH/CRITICAL with fix), trivy vuln/secret (blocking HIGH/CRITICAL), trivy misconfig (non-blocking), license check against `docs/opensource/LICENSE_POLICY.md` (blocking blocklist; LGPL exempted from GPL substring match).
- Release security checklist `docs/security/devsecops/RELEASE_CHECKLIST.md` and open-source artifacts `docs/opensource/{INVENTORY,LICENSE_POLICY,SBOM}.md`; SBOM generator script `docs/opensource/generate-third-party-notices.sh`.

## Rollback posture

- Code rollback: redeploy prior images/revision (compose/env change, no data migration); migrations additive, restore backup if schema incompatible.
- Service fallback: `gateway-python-legacy` remains mounted on `:8103`; stop Rust `gateway` to fall back for routes it serves (media/in-app surfaces already Python-only). There is no monolith rollback service; recover from git history if ever needed.
- Credential broker rollback: restore same-process fallbacks only via documented change; Valkey credential refs expire within 60s TTL; do not revert `credential_provider` to legacy local-only behavior without restoring wiring (DEF-QA-01 fix).
- Lock/data caveats: Valkey loss forces re-login only; PostgreSQL restore requires scratch verification first.

## Related documents

[`docker-and-services.md`](docker-and-services.md), [`configuration.md`](configuration.md), [`backup-and-recovery.md`](backup-and-recovery.md), [`../security/README.md`](../security/README.md), [`../security/devsecops/RELEASE_CHECKLIST.md`](../security/devsecops/RELEASE_CHECKLIST.md), [`../security/devsecops/PIPELINE.md`](../security/devsecops/PIPELINE.md), [`../architecture/12-observability-and-reliability.md`](../architecture/12-observability-and-reliability.md).
