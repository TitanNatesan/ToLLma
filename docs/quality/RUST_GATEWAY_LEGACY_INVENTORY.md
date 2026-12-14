# Rust Gateway Legacy Inventory (W5-03 evidence)

Recommendation: KEEP (legacy Python gateway stays live; Rust gateway stays shadow until W5-04 cutover decision).

## 1. Compose (dual gateways)

- Legacy Python gateway: `docker-compose.yml:108-142` (default profile, `:8101`, `gateway_app`).
- Rust shadow gateway: `docker-compose.yml:153-188` (`rust-gateway` profile, `:8103` shadow).

## 2. Tests (3 files)

- `backend/tests/test_gateway_attachments_edge.py:15`
- `backend/tests/test_sweep_ownership.py:97-98`
- `backend/tests/gateway_seams/test_gateway_sweep.py:68-72`

## 3. Rollback / harness

- `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md:3-5`, `docs/quality/DIFFERENTIAL_ROLLBACK_HARNESS.md:76-113`
- `docs/quality/CUTOVER_CHECKLIST.md:3`, `docs/quality/CUTOVER_CHECKLIST.md:22-29`
- `scripts/differential/diff_edges.sh:9-14`

## 4. Runbooks / dev docs

- `docs/development/MICROSERVICE_DEVELOPMENT.md:10,54,67,112`
- `docs/deployment/OPERATIONS_RUNBOOK.md:22,43`
- `docs/development/RUST_CUTOVER.md:19,37-38`
- `docs/quality/FINAL_PRODUCTION_READINESS_REPORT.md:25,40,192`

Representative subset of 4; remainder of the ~30 doc refs non-blocking for the KEEP decision (full enumeration deferred to W5-04).

## 5. Env / tooling

- `.env.example:54`
- `docs/deployment/ENVIRONMENT_CONFIGURATION.md:43`
- `backend/Dockerfile:69`
- `scripts/dev.sh:1-3`

## 6. Shared modules

- `backend/apps/platform_app/main.py:16,44-45,62` (gateway-OWNED temporary mounts)
- `backend/apps/platform_app/main.py:108-109` (A-03 sweep ownership)
- `backend/src/tollms/api/middleware.py:6`
- `backend/apps/gateway_app/main.py:58-67` (lifespan)

## 7. Explicit non-consumers

- SDK / API-key external consumers: none known.
- Frontend code: none (zero `:8101` hits; wires to `:8000` via `BACKEND_URL` / `NEXT_PUBLIC_API_URL` per `docker-compose.yml:489-491`).
- CI: guide-only unless a workflow path is found (glob found no `.github/workflows`).

## 8. Rust parity refs (non-blocking, docs-only)

- `rust/gateway/src/config.rs:49`, `rust/gateway/src/routes.rs:3158,3254`, `rust/gateway/tests/api.rs:2623`
