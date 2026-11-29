# ADDENDUM 2026-11-29 — `services/clients/{s2,s3,s4,base}.py` renamed (exception to F3/ADR-14 module-dir policy)

## Exception record
`docs/quality/architecture/SERVICE_NAMING_AUDIT.md` F3 (§1F) and `NAMING_AUDIT.md` §3C, plus ADR-14 §module-dir policy,
deferred `services/clients/s*` renames as HIGH-churn / LOW-value and set KEEP. On explicit user instruction
("don't keep a variable as filename … prefer a valid name"), the orchestrator overrode the deferral:

- `s2.py` → `provider_runtime.py` (S1→S2 provider-execution seam; matches canonical `provider-runtime`)
- `s3.py` → `platform.py` (key-context / spend-gate / `api_request_logs` seam; S3 platform partition)
- `s4.py` → `workspace.py` (model-entry / `request_logs` / guardrail-eval seam; S4 workspace partition)
- `base.py` → `transport.py` (shared transport: `base_url`, `internal_post`, `service_headers`)
- Call-site aliases: `provider_runtime_client`, `platform_client`, `workspace_client` (no bare `sN_client` remains in src)

## Why the F3 calculus changed
F3 assumed churn across "all 8 call sites" with nil value. The delta audit proved the real blast radius was
mechanical-only: zero dynamic imports, zero `mock.patch` string targets, only direct imports + aliases in 9 files,
all in owned paths. Rename executed via `git mv` (history tracked), seams suite 49 passed, container import ok,
independent review APPROVED. Value: filenames now state the seam responsibility instead of the stage variable.

## Intentionally kept (still frozen)
- Env var names `S2_BASE_URL` / `S3_BASE_URL` / `S4_BASE_URL` (ADR-14 env policy — values change at cutover, names stay).
- `base_url("s2"/"s3"/"s4")` partition keys in `transport.py` (runtime routing keys, not filenames).
- `service_identity` default `"gateway"`, contract paths, `s2_contract` local `s2_client` fixture (unrelated TestClient).
- Historical docs keep old paths per annotate-only policy; live docs were already filename-agnostic (zero changes needed).

## Standing policy going forward
Module-dir KEEP policy otherwise stands (`apps/*_app`, remaining `services/*`). This addendum covers exactly the four
files above; future renames of frozen-vocabulary paths need the same explicit instruction + this evidence bar
(zero-dynamic-import proof, affected-suite green, independent review).
