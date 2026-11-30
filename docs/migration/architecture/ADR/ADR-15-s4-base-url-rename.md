# ADR-15 — Inter-service base-URL rename (S2/S3/S4 → canonical names)

Status: ACCEPTED (2026-11-30; supersedes the ADR-14 env-var policy only —
ADR-14 itself is not edited, per history-freeze rule).

## Context

ADR-14 (Wave 0) set the env-var policy to KEEP `S2_BASE_URL`/`S3_BASE_URL`/
`S4_BASE_URL` names and change values to canonical DNS. The Python split
has since moved to canonical service identities (`provider-runtime`,
`platform`, `workspace`): `Settings` fields
(`backend/src/tollms/core/config.py:138-152`) now declare canonical names
with legacy aliases, and the gateway transport
(`backend/src/tollms/services/clients/transport.py:31-35`) resolves
canonical-first with legacy fallback. Compose + docs still showed only
the legacy names, so the documented surface lagged the code surface.

## Decision

Canonical-first, one-release compat:

| Canonical (prefer) | Legacy alias (deprecated, one release) | Value (unchanged DNS) |
|---|---|---|
| `PROVIDER_RUNTIME_BASE_URL` | `S2_BASE_URL` | `http://provider-runtime:8000` |
| `PLATFORM_BASE_URL` | `S3_BASE_URL` | `http://platform-workspace:8000` |
| `WORKSPACE_BASE_URL` | `S4_BASE_URL` | `http://platform-workspace:8000` |

- `PLATFORM_WORKSPACE_BASE_URL` stays as a shared alias filling either the
  platform or workspace field when the specific var is unset
  (`config.py:143-152`).
- Precedence everywhere: canonical → shared alias → legacy → unset
  (same-process fallback in Stage 1). No value/DNS change, no behavior change.
- `platform-workspace` keeps PLATFORM/WORKSPACE (+ legacy S3/S4, shared
  alias) UNSET (DECOMP-SELF-001: in-process routers; self-URL would deadlock
  the single uvicorn worker). Only `PROVIDER_RUNTIME`/`S2` is wired there.
- Fail-closed token contract is unchanged, only reworded: empty
  `INTERNAL_SERVICE_TOKEN` is local-dev ONLY with no inter-service base URL
  set (canonical or legacy); any set, or `ENVIRONMENT=prod*`, requires a
  32-byte hex token or boot refuses.

## Compatibility

- Legacy `S2/S3/S4_BASE_URL` keep working for one release (Settings
  `AliasChoices` + transport fallback). Removal no earlier than the release
  after this one, announced in `.env.example`.
- `.env.example` and `docker-compose.yml` carry canonical mappings alongside
  legacy with identical values; commented example values stay equal to the
  Rust edge defaults (`http://provider-runtime:8000`,
  `http://platform-workspace:8000` ×2).

## Rust-untouched note

No `rust/**` change in this rename: the Rust edge keeps its own defaults and
is not re-wired here. Python commented values must stay equal to the Rust
defaults above; any drift is a defect, not a migration.

## Consequences

- New docs/compose reference canonical names; legacy noted as deprecated.
- ADR-14 remains the topology record; this ADR owns only the env-name rename.
