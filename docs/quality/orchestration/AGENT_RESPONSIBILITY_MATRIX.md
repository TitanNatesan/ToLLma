# Agent Responsibility Matrix

Branch: `rust-dev` · Date: 2026-11-26
Rule: mission role (left) is a PROMPT SCOPE; real agent (middle) is the only executable identity. File ownership (right) is enforced by frontmatter — orchestrator prompts must respect it.

## Matrix

| # | Mission role | Real agent | May touch | Must NEVER | Report format |
|---|---|---|---|---|---|
| 1 | Architecture auditor | `general` (read-only prompt) — cross-cuts backend/frontend/rust | nothing (read-only prompt) | edit, commit | Arch notes: layer violations w/ `file:line`, import-direction breaks, `tollms.modules` resightings |
| 2 | Functional analyst | `explore` (+ `general` read-only if cross-module) | nothing | edit | Behavior inventory: endpoints/services/flows per module, gaps vs contracts |
| 3 | Frontend auditor | `reviewer` (diff-scoped) or `general` (read-only prompt for sweep) | nothing | edit, run shell (`reviewer` cannot by config) | Severity-ordered findings w/ `file:line`; UI findings may cite web-design-guidelines |
| 4 | Backend auditor | `reviewer` (diff-scoped) or `general` (read-only prompt for sweep) | nothing | edit, execute | Severity-ordered findings w/ `file:line`; layer-rule citations (router→service→engine→models) |
| 5 | Rust auditor | `general` (read-only prompt, scope `rust/**`) | nothing | edit outside prompt scope | Severity-ordered findings w/ `file:line`; clippy/fmt/test-suite status quoted, not re-run by reviewer |
| 6 | API tester | `tester` | `backend/tests/**` | edit `backend/src/**` to make tests pass | `test.md` report shape (§10-section); failures w/ `file:line` |
| 7 | DB tester / migration checker | `db` (assess) + `tester` (runs migration tests) | `db`: nothing; `tester`: test paths only | `db` never edits; `tester` never edits migrations to force green | `db`: severity-ordered (downgrade correctness, data-loss, lock risk, missing FK indexes); `tester`: pass/fail |
| 8 | Provider/agent/guardrails tester | `tester` | test paths only | edit source adapters/guardrails | Same as 6; extras (cache/reasoning usage) asserted, not hand-waved |
| 9 | Security tester | `tester` (auth/isolation suites) + `reviewer` (static findings) | test paths only / nothing | weaken or skip auth tests; `reviewer` never executes | `tester`: pass/fail w/ isolation evidence (A-B); `reviewer`: severity-ordered w/ threat + `file:line` |
| 10 | Frontend tester (vitest + Playwright) | `tester` | `frontend/**/*.test.*`, `frontend/e2e/**`, `frontend/tests/**` (P2 patch proposes formalizing the last) | edit `frontend/src/**` | `test.md` report shape; Playwright `retries: 0` — flakes evidenced, not retried silently |
| 11 | Integration tester | `tester` (+ `debugger` repro if cross-service failure) | test paths only | edit either side's source | Cross-boundary chain evidenced: UI→API→service→DB→UI per `test.md` frontend-validation |
| 12 | Performance tester | `tester` (timed suites) + `general` (read-only measurement prompt if outside test paths) | test paths only / nothing | commit perf "optimizations" as drive-by; no prod-data probes | Numbers + method (baseline vs after, cache hit_rate where relevant), no adjectives without data |
| 13 | Defect investigator | `debugger` | nothing | edit/apply fix | Root cause + minimal-fix proposal w/ `file:line`; reproduce-first evidence (logs/compose/postgres/agent-browser) |
| 14 | Python implementer | `backend` | `backend/**` only | touch `frontend/**`, `rust/**`, tests-as-source-edits | Diff + pytest evidence; migration shipped with every model change |
| 15 | Rust implementer | `general` (prompt EXPLICITLY scoped: edit `rust/**` only, clippy+fmt+test-suite green) | `rust/**` only per prompt | touch `backend/**` or `frontend/**` in same task | Diff + `cargo test` + clippy/fmt evidence; parity impact on python side flagged, never co-edited (Design doc §5) |
| 16 | DevOps / containers | `debugger` (diagnose) + `general` (prompt-scoped compose/env edits ONLY if orchestrator-approved) | diagnose: nothing; scoped: compose/env paths named in prompt | second stacks, port remaps, `DOCKER_HOST` overrides, localhost-in-container (docker.md NEVER rules) | `compose ps/logs` evidence; no daemon/context changes without orchestrator order |
| 17 | Independent reviewer | `reviewer` | nothing (shell denied by config — orchestrator supplies the diff) | edit, execute, re-bless its own priorrotor: independence = reviewer-never-implements, not rotation (only one reviewer exists) | Severity-ordered (Blocker/Major/Minor), `file:line` refs, explicit PASS/REJECT per scope |

## Ownership quick-reference (for prompts)

- `backend` → `backend/**`. `frontend` → `frontend/**`. `tester` → `backend/tests/**`, `frontend/**/*.test.*`, `frontend/e2e/**` (+ `frontend/tests/**` per P2). `db`/`reviewer`/`debugger`/`explore` → read-only. `general` → whatever the prompt scopes (name paths + read-only-vs-edit every time). `plan` → planning text only.
- Reports (`docs/quality/**`) are written by orchestrator/`general` — never tasked to `reviewer`/`tester`/`debugger`/`db` (their configs deny or lack the path, and report-writing corrupts their read-only/test-only contracts).
- Rust containment (until P7 decided): every rust task prompt to `general` MUST contain: paths (`rust/s1-gateway/...`), commands allowed (`cargo test`, `cargo clippy`, `cargo fmt --check`), forbidden paths (`backend/**`, `frontend/**`), and parity rule (change one side, check the other, never both at once).
