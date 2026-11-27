# Rename Tracker — ToLLma naming mission (orchestrator-maintained)

Statuses: DISCOVERED | APPROVED | RENAMED | TESTING | VERIFIED | BLOCKED.
Only the orchestrator moves rows to APPROVED/VERIFIED. Source of truth for mapping is
`docs/quality/naming/NAMING_AUDIT.md` (§5 table). High-risk renames live in their own section.

## Convention (ratified — see NAMING_AUDIT.md §1)
- Services: role names, no stage ids (`gateway`, `gateway-python-legacy`, `provider-runtime`, `platform-workspace`).
- Python: snake_case/PascalCase/UPPER_SNAKE (verified zero violations); domain packages, role files; contract tokens frozen.
- Rust: role-noun crates/modules (`gateway`, `upstream`, `request_context`); UpperCamel types; wire/env strings dual-read only.
- TypeScript: kebab routes, PascalCase components, `use<Domain>` hooks, `<domain>.ts` services, one `apiBase()`.
- Database: plural tables, soft-delete + `uq_*_live`; physical renames need migration planning (none approved).
- Tests mirror source; migration suites keep `<stage>_<scope>/` names.

## Service waves (per ADR-14 amendment + SERVICE_NAMING_AUDIT.md)
| Wave | Scope | Status |
|---|---|---|
| 0 Decision | canonical set recorded | DONE (pre-existing) |
| 1 Compose + env values + runbook | W1.1–W1.5 (service renames + canonical DNS values + old-DNS aliases + docs/exec parity) | APPROVED — in progress |
| 2 Python identity strings | W2.1–W2.5 (SERVICE_NAME/bodies/titles, caller prefix dual-accept, fixtures) | APPROVED — pending Wave 1 green |
| 3 Rust crate + identity | W3.1–W3.6 (dir+crate, upstream renames, identity/headers/keys, hardenings, rules path) | APPROVED — pending Wave 2 green |
| 4 Env versioning | SKIP (default, never requested) | SKIP |
| 5 Frontend + monolith retirement | rides traffic cutover, never solo | DEFERRED |

## Low-risk renames (non-service)
| Current | Proposed | Location | Status | Evidence |
|---|---|---|---|---|
| L1–L17 (audit §3B) | per mapping | backend (L1–L5) / frontend (L6–L11, L15–L16) / e2e (L12–L14, L17) | APPROVED — batched after Wave 3 | NAMING_AUDIT.md §3B |

## High-risk renames (separate)
| Current | Proposed | Location | Status | Reason blocked or gate |
|---|---|---|---|---|
| DB tables/columns | — | models/*, migrations | BLOCKED | migration planning + compat analysis required (§8) |
| Public API routes | — | api/*/router.py | BLOCKED | separate compatibility analysis required (§8) |
| `backend` monolith service | retire, don't rename | compose | BLOCKED | rides cutover (Wave 5) |
| Secrets/config names | never rename | env/compose | BLOCKED | dual-read window required; out of scope |
