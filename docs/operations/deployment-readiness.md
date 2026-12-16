# Deployment Readiness and Release Policy

## Status: NOT AUTHORIZED for production

No production deployment target exists in this repository. Docker Compose is the only deployment mechanism and is **dev-grade**: all published host ports are loopback-bound, there is no TLS termination/reverse proxy, no production image build/target, no staging/production compose overlay, no external secret store, no centralized logging/metrics collector, and no automated backup schedule. **Production cutover is not authorized**; local verification and local Rust-edge live operation are not production approval.

## What exists today (local/dev stack)

- 12 Compose service definitions (11 long-running + one-shot `migrate`) with fixed/loopback ports, three networks, healthchecks, resource caps, 8 named volumes; one-shot `migrate` service (`alembic upgrade heads`, head `p4a_async_runtime`).
- Dual public API edges: Rust `gateway` (`:8101`) is the authoritative public LLM chat edge (chat/responses/messages/models/me; media 422 stubs); `platform-workspace` (`:8000`) is the authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations` with its own API-key policy/guardrail/idempotency/accounting pipeline) and owns platform/workspace APIs, canonical PostgreSQL accounting, in-app streaming/attachments/pickers, and the single durable worker + schedulers; `provider-runtime` (`:8102`) canonical provider execution (10 endpoints + probe); internal ML sidecars; `frontend` dev server (`:3000`). No Python public LLM chat gateway exists; Python legacy edge `gateway-python-legacy`/`:8103` removed. Cross-edge policy-drift risk/contract-test ownership is a tracked limitation.
- Exact internal service-identity allowlists + HS256 service JWT binding; per-principal 20/60s fail-closed rate limits on mutating/high-risk routes; canonical accounting (`usage_ledger` + durable `budget_holds`) is financial authority and Valkey is operational only.
- Fail-closed boot gates for prod posture (`ENVIRONMENT=prod*`): `SECRET_KEY`/`JWT_SECRET`/`INTERNAL_SERVICE_TOKEN`/`SERVICE_JWT_SECRET` validation, `DEBUG=false`, Rust gateway downstream readiness gate.
- Manual QA remediation 2026-12-15: all 11 `DEF-QA` defects resolved and re-tested; evidence archived under `docs/archive/quality/manual-qa/`. Later architecture changes are documented in active docs; local stack rebuild/migrations to `p4a_async_runtime` verified by implementation phases (tests/live validation in progress; not production approval).

## Required before any production deployment (unimplemented)

| Area | Requirement |
|---|---|
| Images | Production Dockerfiles/targets: no dev dependency group, no `--reload`/dev server, non-root users for embd/ocr/backend/frontend, digest-pinned base images, registry/retention policy |
| Network/edge | TLS termination + reverse proxy (HTTP/2 as needed) in front of loopback/private apps; `TRUSTED_PROXIES` explicitly configured for the Rust edge direct proxy peer IPs/CIDRs (Rust trusts no peer by default, including loopback/private) and for Python platform as needed (Python additionally trusts loopback/private direct peers by default); `BACKEND_CORS_ORIGINS` and `NEXT_PUBLIC_API_URL` production domains; no loopback-only assumption exposed directly |
| Secrets | External secret store or root-owned 0600 env outside repo; per-service secret scoping; rotation schedule; KEK rotation approval gates signed (currently frozen on v1) |
| Environment | `ENVIRONMENT=prod`/`prod*`, `DEBUG=false`; unique random `SECRET_KEY`, `JWT_SECRET`, `INTERNAL_SERVICE_TOKEN` (32-byte hex), `SERVICE_JWT_SECRET` (distinct); real OAuth/SMTP/provider credentials as needed |
| Database | Single Alembic head (`p4a_async_runtime`) + `alembic check` green; backup strategy implemented/encrypted/off-host; restore drill performed and logged; migration downgrade tested; plan maintenance window for `acct_p3_canonical_ledger` on populated production tables (`budget_holds` ACCESS EXCLUSIVE/DDL/update/indexes in single transaction), acknowledge `request_logs` backfill index scalability note, narrow `projection='none'` downgrade-guard shared-id edge, and `request_logs.message_id` guard index note (final review verdict APPROVE_WITH_NOTES) |
| Readiness gate | Ratified readiness gate definition and signed evidence (historical checklist gates partially stale; service probes exist); cutover approval from owner |
| Observability | Collector/log aggregation/metrics/dashboards/alerting (none shipped); health probe monitoring; retention policies for logs |
| Backups | Automated PostgreSQL (and Qdrant/storage) backup schedule, encryption, retention, documented restore drill (RTO/RPO unratified) |
| Capacity/perf | Load/latency benchmark against target hardware/deployment; resource sizing beyond compose backstops; multi-replica policy decision (schedulers/single durable worker currently single-active replica; row claims/locks not leader election; generation/streaming registry process-local) |
| Security review | Production release checklist (`docs/security/devsecops/RELEASE_CHECKLIST.md`): trust-security workflow green (gitleaks/semgrep/osv/trivy/license), SBOM/third-party notices regenerated, license policy check, outstanding findings disposition, threat model/accepted risks re-confirmed; mTLS/provider-dial DNS pinning/general hardening decision; **dual public-edge policy-parity review** (Rust LLM chat vs platform public media API) and cross-edge contract-test ownership decision; explicit `PROVIDER_RUNTIME_BASE_URL` (no `PROVIDER_RUNTIME_ALLOW_EMBEDDED` in production) |
| Cutover/rollback | Cutover checklist execution and rollback rehearsal; historical Python fallback edge no longer exists (roll back via code/image revision only); credential broker hardening (mTLS/caller checks before external exposure) |

## Environment model reality

- `ENVIRONMENT` values `local`, `dev`, `test`, `staging`, `prod`, `production` (or `prod*`) are accepted; only `prod*` changes security posture gates/headers. "Staging" exists only as a restore-target naming in backup procedures, not a deployed environment.
- No compose overlay exists for prod/staging; compose comments state production cutover not authorized.

## Release/security gates in repo

- CI (`.github/workflows/ci.yml`): compose config with placeholder `.env`, Rust gateway (`cargo test --locked`, clippy `-D warnings`, `cargo fmt --check`), frontend (`tsc --noEmit`, lint, vitest), backend pytest + `alembic check` via compose against Postgres/Valkey (qdrant/embd/ocr/laya intentionally not started; live tests skip).
- Trust/security workflow (`.github/workflows/trust-security.yml`, policy in `docs/security/devsecops/PIPELINE.md`): gitleaks (blocking), semgrep (non-blocking first cycle/SARIF), OSV (blocking HIGH/CRITICAL with fix), trivy vuln/secret (blocking HIGH/CRITICAL), trivy misconfig (non-blocking), license check against `docs/opensource/LICENSE_POLICY.md` (blocking blocklist; LGPL exempted from GPL substring match).
- Release security checklist `docs/security/devsecops/RELEASE_CHECKLIST.md` and open-source artifacts `docs/opensource/{INVENTORY,LICENSE_POLICY,SBOM}.md`; SBOM generator script `docs/opensource/generate-third-party-notices.sh`.

## Rollback posture

- Code rollback: redeploy prior images/revision (compose/env change, no data migration); migrations additive except `acct_p3_canonical_ledger` downgrade is destructive/guarded — restore backup if schema incompatible rather than relying on downgrade.
- Service fallback: no Python legacy edge/monolith exists in Compose; rollback is at image/revision level only (recover older edge via git history if explicitly rebuilt). Public media/in-app surfaces are platform-owned and unaffected by Rust edge image rollback.
- Credential broker rollback: platform/provider-runtime share the implemented broker; Valkey credential refs expire within 60s TTL; do not revert runtime credential router to legacy local-only behavior without restoring wiring.
- Lock/data caveats: Valkey loss forces re-login only; PostgreSQL restore requires scratch verification first; canonical accounting/usage_ledger must remain consistent with legacy projections on restore (migration guards/backfill notes apply).

## Related documents

[`docker-and-services.md`](docker-and-services.md), [`configuration.md`](configuration.md), [`backup-and-recovery.md`](backup-and-recovery.md), [`../security/README.md`](../security/README.md), [`../security/devsecops/RELEASE_CHECKLIST.md`](../security/devsecops/RELEASE_CHECKLIST.md), [`../security/devsecops/PIPELINE.md`](../security/devsecops/PIPELINE.md), [`../architecture/12-observability-and-reliability.md`](../architecture/12-observability-and-reliability.md).
