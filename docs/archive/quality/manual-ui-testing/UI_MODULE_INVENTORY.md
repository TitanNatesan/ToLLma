# ToLLma UI Module Inventory (from codebase, 2026-11-30)

Source: `frontend/src/app/**` routes + `Shell.tsx` guards. Every row must be exercised in the browser.

| # | Module | Route(s) | Key features | Guard |
|---|---|---|---|---|
| 1 | Chat draft (home) | `/` | Composer, model selector, streaming, branch/edit/regen/compact, search, intelligence panel | session |
| 2 | Conversation | `/c/[id]` | Same workspace by ID, adopts route on first send | session |
| 3 | Login/Signup | `/login`, `/signup` | AuthCard, email+password, show/hide, Google OAuth, legal footer | public |
| 4 | OAuth/forgot/reset/verify | `/auth/*`, `/verify` | Callback, forgot, reset (?token=), email verify (?token=,?invite=) | public |
| 5 | Providers+Models | `/providers` | Wizard CRUD, enable/disable/delete, health refresh, scope switch, model filter/register/detail/capabilities/reliability/catalog | session |
| 6 | API keys | `/api-keys` (+`?key=`) | List/search, create+raw-once, rotate/enable/disable/delete, detail, analytics, budget, IP rules, perms | session |
| 7 | Agents | `/agents`, `/agents/[id]` | List/search/new, versions publish/rollback, grants, test-invoke, run inspector, approvals | session |
| 8 | Prompts | `/prompts`, `/prompts/[id]` | List/search/archive, versions, publish/rollback, delete, playground test-run | session |
| 9 | Prompt logs | `/prompt-logs` | Panel, filters, scores, settings (?tab=settings→/settings#logging), perm-denied state | session |
| 10 | Guardrails | `/guardrails` (+`?policy=`) | Policies/triggers/templates tabs, form/edit/trigger-history/gallery, key-scoped section | session |
| 11 | Knowledge | `/knowledge`, `/knowledge/[id]` | CRUD, documents, retrieval config, retrieve playground, migration, delete | session |
| 12 | Memory | `/memory` | Facts table/filter, CRUD dialog, recall test | session |
| 13 | Tools | `/tools` | Registry, MCP, secrets; org/personal scope | session |
| 14 | Traces | `/traces`, `/traces/[id]` | List/filter, span tree, cost/latency cards | session |
| 15 | Evals | `/evals`, `/evals/[id]` | Datasets, items add/bulk-import, runs, results, compare | session |
| 16 | Analytics | `/analytics` | KPIs, timeseries/heatmap/breakdown, tables, export, range picker, org embed | session |
| 17 | Budgets | `/budgets` (+`?pool=`) | Pool CRUD, usage bar, events ledger, delete | session |
| 18 | Admin | `/admin` (+`#section`) | Overview/users/providers/models/usage/tokens/costs/errors/health/cache/media/keys/catalog/compliance; ForbiddenState | platform_admin |
| 19 | Settings | `/settings` (+`#section`) | Profile/chat/account/sessions/logging/orgs/embeddings(admin-only)/privacy/retention/cookies/data-rights/danger-zone | session |
| 20 | Organizations | `/organizations/[id]` (+`?section=`), `/organizations/invites`, `/invite/[token]` | Members/teams/sets/audit/ops/budget/settings, leave; invitations accept/reject; invite landing | session (invite landing public) |
| 21 | Docs | `/docs`, `/docs/openai|anthropic|authentication|advanced` | Static quickstarts, streaming, models, auth, budgets, responses/media | session (Shell allowlist; D2 gated, see results) |
| 22 | Trust | `/trust`, `/trust/security|subprocessors|disclosure` | Hub, posture+policy registry, subprocessors, vuln-report form | mixed (hub+security: session; disclosure+subprocessors: public) |
| 23 | Legal | `/legal`, `/legal/[slug]` | Index+seed fallback, reaccept banner, viewer | public |
| 24 | Health | `/health` | Next.js + backend liveness cards | public |
| 25 | Notifications | `/notifications` | Cards, unread badge, mark-read, filters | session |
| 26 | Public share | `/share/[token]` | Read-only conversation, meta/view-count, expired-link error | public |
| 27 | Global chrome | all | Sidebar nav/panels, command palette, search modal, share dialog, shortcuts, toaster, verification banner, deletion warning | — |
| 28 | Error states | `error.tsx`+`loading.tsx` ×13 routes | Boundaries, loading states, retry | — |

68 Playwright specs exist (`frontend/e2e/`); config: `baseURL :3000`, `workers 1`, `retries 0`,
`setup → chromium(storageState)`.
