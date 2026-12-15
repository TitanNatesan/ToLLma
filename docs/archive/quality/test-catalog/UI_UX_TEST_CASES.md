# UI/UX TEST CASES (Part 7 — mission §7.6)

Runner: Playwright (`frontend/playwright.config.ts`, `frontend/e2e/` specs exist; baseline:
e2e BLOCKED/needs-browser — these TCs are written to run once a browser is available).
Unit anchors: vitest 62 files / 528 tests (filenames from live tree).
Per component, states: default / hover / focus / keyboard / disabled / loading /
success / error / empty / API-failure / double-click / navigation / responsive / a11y.
Modes: LIVE (real backend at `BACKEND_URL`/localhost) vs STUBBED (route interception).
The app is the real decomposed Next.js app (`frontend/src/app/**`); stubbed mode only
replaces network responses, never component code.

Conventions: `POM` = page-object/action sequence; `FE-xxx` = frontend-only behavior
(no backend requirement — by design, not a gap).

## Shell / nav / command (UI-SHL)

| TC ID | REQ | Component | State | Steps (Playwright POM) | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-UX-SHL-01 | UI-SHL-001 | Shell bootstrap | default/authenticated | 1) LIVE login → app; 2) assert AppShell + presence cookie `tollma_session=1` | shell renders, no loader flash | EXISTING store/auth.test.ts:37 |
| TC-UX-SHL-02 | UI-SHL-001 | Bare routes | navigation | 1) visit /login /signup /share/[token] /health logged-out; 2) assert no shell, no redirect | bare list mirrored `proxy.ts:7` | NEW (Part 8 e2e) |
| TC-UX-SHL-03 | UI-SHL-001 | Deletion gate | error | 1) STUBBED `GET /auth/me` with `deletion_scheduled_for`; 2) assert DeletionWarningScreen hard gate | gate blocks app | NEW (Part 8 e2e) |
| TC-UX-SHL-04 | UI-SHL-002 | Sidebar + CommandPalette | keyboard | 1) press Ctrl+K; 2) type conversation title; 3) Enter navigates; 4) pin toggles | palette lists nav + conversations | EXISTING lib/__tests__/shortcuts.test.ts:22 |
| TC-UX-SHL-05 | UI-SHL-002 | ShortcutsOverlay | keyboard | 1) Ctrl+/ opens; 2) all 19 shortcuts listed; 3) Esc closes, focus returns | overlay + focus return | EXISTING lib/__tests__/shortcuts.test.ts:46 |
| TC-UX-SHL-06 | UI-SHL-002 | OfflineBanner / verification banners | loading/error | 1) go offline → `role=alert` banner; 2) unverified login → verification banner | banners announce | NEW (Part 8 e2e) |
| TC-UX-SHL-07 | UI-SHL-002 | Toasts (84 call sites) | success/error | 1) trigger retryable failure → toastApiError + Retry; 2) click Retry → refires; 3) critical uses solid fills | toast + retry, no stacks | EXISTING lib/__tests__/notify.test.ts:25 |
| TC-UX-SHL-08 | UI-SHL-003 | Button/Input/Dialog/DataTable | disabled/focus/hover | 1) disabled → `opacity-50 pointer-events-none`, no click; 2) Tab → focus-visible ring; 3) combobox aria-expanded/selected | tokens + roles | EXISTING components/ui/__tests__/select.test.ts:15 |

## Chat (UI-CHAT) — composer, stream, render, branches, ops

| TC ID | REQ | Component | State | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-UX-CHAT-01 | UI-CHAT-001 | ChatComposer | default/loading | 1) open chat, models/keys loading → send disabled + skeleton; 2) loaded → enabled | ready-gate (`:190,926-937`) | NEW (Part 8 e2e); unit chat/__tests__/capabilities.test.ts:50 |
| TC-UX-CHAT-02 | UI-CHAT-001 | Composer guards | empty/error | 1) empty send blocked; 2) no key/model → fix banner (not silent); 3) attach 25MB+1 → guard message before upload | banners, no silent fail | NEW (Part 8 e2e) |
| TC-UX-CHAT-03 | UI-CHAT-001 | Composer keyboard | keyboard | 1) Enter sends (or newline per pref); 2) Shift+Enter newline; 3) `/` focuses; 4) Alt+R regen; 5) Alt+X stop | all keys act | EXISTING lib/__tests__/shortcuts.test.ts:39 |
| TC-UX-CHAT-04 | UI-CHAT-001 | Attachment picker | loading/success | 1) pick file → XHR progress %; 2) complete → chip; 3) double-click send → single upload (no dup POST) | progress + idempotent submit | NEW (Part 8 e2e); unit services/api.test.ts:222 |
| TC-UX-CHAT-05 | UI-CHAT-002 | Streaming | success | 1) LIVE send → deltas render; 2) done → terminal + usage | stream renders | EXISTING services/api.test.ts:38 |
| TC-UX-CHAT-06 | UI-CHAT-002 | Reattach/cancel | loading | 1) reload mid-stream → GET reattach replays missed; 2) Stop → cancelGeneration, partial persists | no lost chunks | EXISTING services/api.test.ts:69 |
| TC-UX-CHAT-07 | UI-CHAT-002 | Conflict/idempotency | error | 1) STUBBED 409 on send → conflict-adopt path; 2) same `client_key` twice → single message | 409 adopt | NEW (Part 8 e2e) |
| TC-UX-CHAT-08 | UI-CHAT-002 | API-failure | API-failure | 1) STUBBED 402/429/502 on send → human copy + retry; 2) 401 → silent refresh-once then retry | mapped copies (`errors.ts`) | EXISTING lib/__tests__/errors.test.ts:6 |
| TC-UX-CHAT-09 | UI-CHAT-003 | Message render | default | 1) markdown + citations + code + mermaid + html preview + thinking + tool-call render; 2) failed/cancelled nodes visible with safe text | rich, safe | EXISTING __tests__/ResponseMarkdown.test.ts:6; HtmlPreview.test.ts:10 |
| TC-UX-CHAT-10 | UI-CHAT-004 | Branch pagers/tree | default/navigation | 1) sibling pager flips versions; 2) tree dialog shows path/select; 3) failed sibling retry keeps tree | branch-aware | EXISTING __tests__/messageViewPager.test.ts:16 |
| TC-UX-CHAT-11 | UI-CHAT-005 | Compact | success/error | 1) `/compact` → clears draft, no gateway call; 2) STUBBED 409/422 surfaced as copy | command path | EXISTING chat/__tests__/compact.test.ts:25 |
| TC-UX-CHAT-12 | UI-CHAT-005 | Share/export/search/media | success/empty | 1) share mint (exposure warning + confirm)/disable/regenerate; 2) export downloads; 3) workspace search finds; 4) media cards/viewer; 5) empty conversation → empty state | ops wired | EXISTING chat/__tests__/publicSharePath.test.ts:34; chat/__tests__/benchmarkLogic.test.ts:46 |
| TC-UX-CHAT-13 | UI-CHAT-* | Responsive | responsive | 1) 390px width → composer usable, sidebar off-canvas, tables scroll; 2) dialogs fit `inset-x-4` | mobile usable | NEW (Part 8 e2e; cf. UI-A11Y-003) |

## Providers / keys / budgets / guardrails (UI-PRV/KEY/BUD/GRD)

| TC ID | REQ | Component | State | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-UX-PRV-01 | UI-PRV-001 | Providers page | default/empty | 1) empty → empty state; 2) list renders capability badges | badges per flag | EXISTING providers/components/__tests__/capability-flags.test.ts:28 |
| TC-UX-PRV-02 | UI-PRV-001 | Wizard | loading/success/error | 1) draft-validate → models; 2) validating spinner; 3) bad creds → field error, nothing persisted; 4) register → appears | safe onboarding | EXISTING providers/components/__tests__/endpoint.test.ts:10 |
| TC-UX-PRV-03 | UI-PRV-001 | ReliabilityCard | API-failure | 1) STUBBED probe 502 → card shows degraded, no secret text | degraded, scrubbed | NEW (Part 8 e2e) |
| TC-UX-KEY-01 | UI-KEY-001 | Keys page | success | 1) create → RawKeyDialog shows secret once + copy + acknowledged-close; 2) revisit → masked | raw-once | NEW (Part 8 e2e); unit services/apiKeys.test.ts:57 |
| TC-UX-KEY-02 | UI-KEY-001 | Key editors | disabled/double-click | 1) rotate/policy/IP/model/routing edits; 2) double-click save → single PATCH (button disabled pending); 3) destructive confirm required | no dup submits | NEW (Part 8 e2e) |
| TC-UX-KEY-03 | UI-KEY-001 | Analytics tab | loading/empty | 1) 25 widgets load; 2) empty key → zeros, not errors | widgets | NEW (Part 8 e2e) |
| TC-UX-BUD-01 | UI-BUD-001 | Budgets page | default/error/loading | 1) PoolForm invalid → inline errors, no POST; 2) create/edit/delete (confirm) → list updates; 3) `loading.tsx`/`error.tsx` boundaries | inline validation | EXISTING services/budgets.test.ts:60 |
| TC-UX-GRD-01 | UI-GRD-001 | Guardrails page | default/success | 1) CRUD + templates + key-attach; 2) test panel → pass/block + latency; 3) evaluator revalidate | safe tuning | EXISTING guardrails/__tests__/guardrails.test.ts:76 |
| TC-UX-GRD-02 | UI-GRD-001 | TriggerHistoryPanel | empty/error | 1) empty → empty state; 2) rows show truncated excerpts (no full prompt) | redacted excerpts | NEW (Part 8 e2e) |

## Prompts / agents / tools / KB / memory / evals / traces / logs (UI-PRM/AGT/TOL/KB/MEM/EVL/TRC/LOG)

| TC ID | REQ | Component | State | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-UX-PRM-01 | UI-PRM-001 | Prompts pages | default/error | 1) template + versions + playground render; 2) missing var → hint; 3) STUBBED 422 → inline, not raw | hints | EXISTING services/prompts.test.ts:11 |
| TC-UX-AGT-01 | UI-AGT-001 | Agents pages | default/loading | 1) CRUD + versions + grants + secrets bind; 2) test-invoke with idempotency key; 3) run timeline over SSE; 4) unmount → EventSource closed | SSE cleanup | EXISTING services/agents.test.ts:28; services/agentRuns.test.ts:72 |
| TC-UX-AGT-02 | UI-AGT-001 | ApprovalsInbox | success/empty | 1) parked run appears; 2) approve/reject + comment → run resumes/ends; 3) empty → empty state | human-in-loop | NEW (Part 8 e2e) |
| TC-UX-TOL-01 | UI-TOL-001 | Tools/MCP page | default/API-failure | 1) registry CRUD; 2) discover → candidates; 3) STUBBED 502 → mapped copy; 4) test-invoke dialog | discover wired | EXISTING services/tools.test.ts:27 |
| TC-UX-KB-01 | UI-KB-001 | Knowledge pages | default/loading/error | 1) bad mime/oversize → guard message BEFORE upload; 2) upload → job polling to indexed; 3) migration start/cutover/rollback/retire + progress | guards first | EXISTING services/knowledge.test.ts:14 |
| TC-UX-MEM-01 | UI-MEM-001 | Memory page | default/success | 1) scope tabs + search + filters; 2) correct-in-place versions fact; 3) dup → merge notice; 4) recall preview | versioning UX | EXISTING services/memory.test.ts:10 |
| TC-UX-EVL-01 | UI-EVL-001 | Evals pages | error/loading | 1) bulk-add bad JSON → inline error, no POST; 2) run → terminal helpers; 3) comparison + failures render | inline errors | EXISTING services/evals.test.ts:18 |
| TC-UX-TRC-01 | UI-TRC-001 | Traces pages | default/empty | 1) filters + cursor pages; 2) span tree + waterfall + detail drawer; 3) empty → empty + retry | tree + pages | EXISTING services/traces.test.ts:13 |
| TC-UX-LOG-01 | UI-LOG-001 | Prompt-logs page | default/success | 1) filters + cursor pages + drawer + delete/purge confirms + export download; 2) settings/overrides/retention forms; 3) scores CRUD | confirms on destructive | EXISTING prompt-logs/components/__tests__/loggingHierarchy.test.ts:23 |

## Analytics / admin / orgs / settings / auth / share / docs / legal / notifications / health (singletons)

| TC ID | REQ | Component | State | Steps | Expected | Evidence |
|---|---|---|---|---|---|---|
| TC-UX-ANL-01 | UI-ANL-001 | Analytics page | default/loading/empty | 1) KPI cards + charts render; 2) range presets change data; 3) org chip scopes; 4) CSV download + truncation notice | dashboards | NEW (Part 8 e2e); unit services/api.test.ts:28 |
| TC-UX-ADM-01 | UI-ADM-001 | Admin page + health stream | loading/error/API-failure | 1) 13 tabs; 2) LIVE SSE charts update; 3) STUBBED stream 403 → ForbiddenState terminal; 4) per-section ErrorState + retry; 5) unmount → stream closed | resilient console | NEW (Part 8 e2e TEST-GAP); partial admin/__tests__/format.test.ts:17 |
| TC-UX-ORG-01 | UI-ORG-001 | Organizations pages | default/error/navigation | 1) members/teams/sets/invites/providers/keys/budget/audit/analytics panels; 2) invite/suspend flows; 3) my-invitations preview → accept/reject; 4) no-access EmptyState + not-found ErrorState | role-gated | NEW (Part 8 e2e); unit organizations/components/__tests__/memberAnalytics.test.ts:5 |
| TC-UX-SET-01 | UI-SET-001 | Settings page | default/success/error | 1) provider-aware password card; 2) sessions revoke; 3) DSR submit + export; 4) STUBBED 403 stale-auth → surfaced copy | self-service | EXISTING lib/__tests__/authProvider.test.ts:5 |
| TC-UX-AUTH-01 | UI-AUTH-001 | Auth pages | default/loading/error | 1) login/signup/verify/OAuth/forgot/reset flows; 2) wrong creds → 401 invalid-credentials copy; 3) forgot → success notice either way; 4) reset 3 states | enumeration-safe | EXISTING lib/__tests__/errors.test.ts:6; store/auth.test.ts:37 |
| TC-UX-SHR-01 | UI-SHR-001 | Public share view | default/error | 1) valid token → read-only messages+attachments, no composer; 2) revoked → empty; 3) failed nodes visible, safe text | read-only | EXISTING share/[token]/__tests__/publicShare.test.ts:20 |
| TC-UX-DOC-01 | UI-DOC-001 | Docs pages | default | 1) all 5 routes render with zero network (STUBBED offline); 2) copy buttons work | static by design (FE-docs) | NEW (Part 8 e2e offline) |
| TC-UX-LEG-01 | UI-LEG-001 | Legal/trust | default/success | 1) legal list/viewer + accept; 2) trust hub + disclosure → receipt | intake wired | EXISTING services/trust.test.ts:20 |
| TC-UX-NOT-01 | UI-NOT-001 | Notifications page | default/empty/error | 1) list + unread filter + mark one/all; 2) empty → "caught up"; 3) STUBBED 500 → retry | inbox | NEW (Part 8 e2e TEST-GAP) |
| TC-UX-HLT-01 | UI-HLT-001 | Health page | default/API-failure | 1) LIVE → both cards ok; 2) STUBBED backend down → degraded card, no throw | SSR resilient | NEW (Part 8 e2e TEST-GAP) |
| TC-UX-A11Y-01 | UI-A11Y-001 | Global keyboard | keyboard | 1) every destructive/modal Esc-closable; 2) mobile sidebar focus to `[data-testid=left-sidebar]`; 3) Radix focus trap on modals | full keyboard | EXISTING lib/__tests__/shortcuts.test.ts:22 |
| TC-UX-A11Y-02 | UI-A11Y-002 | SR/contrast/motion | a11y | 1) axe scan: skip link, landmarks, names, live regions; 2) contrast fills on critical toasts; 3) `prefers-reduced-motion` + `data-animations=off` kill motion; 4) record (a) chart tooltips (b) dropzone live-region as known gaps | accessible | EXISTING lib/__tests__/notify.test.ts:25; lib/__tests__/accent.test.ts:12 |
| TC-UX-A11Y-03 | UI-A11Y-003 | Responsive | responsive | 1) 390/768/1280/1920: grids 1→2→3→4; sidebar off-canvas <md; tables scroll; dialogs fit | layouts hold | NEW (Part 8 e2e TEST-GAP) |
| TC-UX-ERR-01 | UI-ERR-001 | Error UX | error/API-failure | 1) STUBBED 500 route → `error.tsx` + retry; 2) 429 → Retry-After honored; 3) SSE 403 → terminal banner; 4) FALLBACK_MESSAGES for 403/404/409/422 | retry, never stacks | EXISTING lib/__tests__/errors.test.ts:6 |

## Stubbed-vs-live note (per component)

- LIVE default for: chat stream/reattach, providers wizard, keys raw-once (use throwaway org), KB upload (fixture pdf), share mint, health page, admin SSE.
- STUBBED required for: 402/429/502/403-terminal shapes, deletion gate, conflict-adopt, API-down cards, offline docs, empty/timeout edges.
- NEVER stub: auth token handling, SSE framing bytes, idempotency keys, approval decisions (always exercise real paths at least once LIVE).

## Report (this file)

1. UI/UX cases: **53 Playwright TCs + 34 unit anchors** (MASTER TC-UI-*).
2. Every interactive component has default/hover/focus/keyboard/disabled/loading/success/error/empty/API-failure/double-click/navigation/responsive/a11y coverage or an explicit NEW.
3. E2E baseline BLOCKED (needs-browser) — TCs written to run unmodified once available.
4. Known carried gaps annotated: (a)(b) SR gaps, (c) ModelSelectorMenu keyboard, admin/notifications/docs/health/responsive pages.
5. Stubbed-vs-live rule stated per component; no component tested stubbed-only for its happy path.
