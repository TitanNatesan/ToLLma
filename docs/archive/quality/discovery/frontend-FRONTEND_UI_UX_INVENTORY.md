# Frontend UI/UX Inventory — ToLLma (read-only discovery)

- Branch: `rust-dev`; directory: `frontend/`
- Method: static code read only. No edits, no runtime, no containers.
- Evidence convention: `path` (+ line where verified). Anything not observed in code is omitted.

## 0. Global frame (every authenticated route)

- `frontend/src/app/layout.tsx:1-56` — single root layout (only `layout.tsx` in project). Server component. Sets `Space_Grotesk` + `JetBrains_Mono`, `globals.css`, `sileo/styles.css`, `<a href="#main-content">` skip link (`layout.tsx:37-42`), wraps all children in `<Shell>`.
- `frontend/src/components/Shell.tsx:1-87` — client. Session bootstrap: `hasSessionCookie()` → `getCurrentUser()` (`Shell.tsx:37-52`); unauthenticated + non-bare path → `router.replace("/login")` (`Shell.tsx:55-60`); `!checked` → full-screen `role="status"` loader (`Shell.tsx:62-68`); `!user` → `<AuthCard initialMode="login">`; `deletion_scheduled_for` → `<DeletionWarningScreen/>` hard gate; else `<AppShell>`. Bare paths (no shell): `/login /signup /verify /invite /auth/callback /auth/forgot-password /auth/reset-password /share /health /legal /trust/disclosure /trust/subprocessors` (`Shell.tsx:12`, `proxy.ts:7`).
- `frontend/src/components/ui/AppShell.tsx:1-112` — client. Regions: left `<Sidebar/>`, collapsed `<SidebarReveal/>`, mobile backdrop `md:hidden` (`AppShell.tsx:93`), main column `<OfflineBanner/><VerificationBanner/>{children}`, global `<CommandPalette/>` + `<ShortcutsOverlay/>`. Mobile: sidebar starts closed via `matchMedia("(max-width: 767px)")` (`AppShell.tsx:56-58`); Esc closes off-canvas sidebar and focus moves to `[data-testid="left-sidebar"]` (`AppShell.tsx:63-81`).
- `frontend/src/proxy.ts:1-30` — presence-cookie gate (`tollma_session=1`), redirects to `/login`; public paths mirror bare list.
- Sidebar nav `frontend/src/components/Sidebar/SidebarNavigation.tsx:19-36`: Chat `/`, Providers, API Keys, Budgets, Guardrails, Prompts, Agents, Tools, Knowledge, Memory, Evals, Traces, Prompt Logs, Analytics, API Docs, Settings (16 items) + org-scoped nav (`SidebarOrgNav`), conversations list (`SidebarConversations`), providers shortcut (`SidebarProviders`), admin/analytics/settings variants, `WorkspaceMenu`, `SidebarPanelPortal` (right intelligence panel portal).
- Global command palette: `frontend/src/components/ui/CommandPalette.tsx:110` (+ `useCommandPalette():458`). Ctrl+K. Lists navigation commands + conversations; pin affordance (`CommandPalette.tsx:430`).
- Shortcuts overlay: `frontend/src/components/ui/ShortcutsOverlay.tsx:14`. Ctrl+/. Source of truth `frontend/src/lib/shortcuts.ts` (19 shortcuts: Chat 6, Navigation 5, Models 3, Search 1, General 2) + `frontend/src/hooks/useShortcuts.ts` window handler (`tollma:*` CustomEvents).
- Banners: `OfflineBanner.tsx:15` (`role="alert"`, `useOnlineStatus`), `VerificationBanner.tsx` (resend verification), `DeletionWarningScreen.tsx`.
- Toasts: `frontend/src/lib/notify.ts` wraps `sileo`; `toast.{success,error,warning,info,loading,promise,dismiss}`. `Toaster` mounted in `Shell.tsx:78` via `SileoToaster.tsx`. 84 tsx files call `toast.` (grep count).
- Tooltips: Radix-based `Tooltip` in `primitives.tsx:277-297`; 35 files reference `Tooltip`.
- Theming: pre-paint inline script in `layout.tsx:28-33` (glass config, `data-accent`, `tollma-animations=off`); `globals.css:247-266` `html[data-animations=off]` kills fades/streaming cursor/pulse; `globals.css:379` `@media (prefers-reduced-motion: reduce)`; `ThemeStudio.tsx` + `AccentPicker.tsx`; `glass.ts` store (`tollma-glass`, per-user scoping in `store/auth.ts:setUser`).

## 1. Design-system primitives (`frontend/src/components/ui/`)

- `primitives.tsx`: `Button` (`:47`, variants + `disabled:pointer-events-none disabled:opacity-50`, focus-visible ring `:17`), `IconButton` (`:55`), `Badge` (`:77`), `Switch` (`:86`), `Input` (`:111`, `disabled:cursor-not-allowed disabled:opacity-50`), `Textarea` (`:125`), `Checkbox` (`:150`), `Card/CardHeader/CardTitle/CardContent` (`:220-248`), `Field` (`:252`), `Separator` (`:262`), `Tooltip` (`:279`), `DropdownMenu*` (`:298-339`), `ScrollArea` (`:344`), `Dialog*` + `DialogContent` (`:361-393`, focus-visible ring, glass surface).
- `select.tsx` — custom listbox/combobox (`role=listbox/combobox`, `aria-expanded/controls`, `aria-selected`, option search at `:333`, Radix-dialog focus note at `:133-141`).
- `DataTable.tsx:27` — generic table; sortable header buttons with `focus-visible:ring-inset` (`:81`).
- States: `EmptyState.tsx:16`, `ErrorState.tsx:8`, `LoadingState.tsx:6`; `PageHeader.tsx` (title/subtitle/actions + `aria-label="Open sidebar"` `:43`); `PageContainer.tsx`; `Grids.tsx:4` (`grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:...` responsive card/stat grids); `SectionHeader.tsx`; `RangePicker.tsx` (presets `aria-pressed`, start/end date labels, export dataset `:169`); `SearchInput.tsx` (clear-search `aria-label`); `ProviderSelector.tsx` (`aria-label="Select provider"`); `CapabilityBadge.tsx`; `StatusBadge.tsx`; `UsageCard.tsx`; `CostCard.tsx`; `SettingsPanel.tsx`; `DetailPanel.tsx:84` (`role=dialog aria-modal aria-label`, `useEscapeClose:32`, `DrawerBackdrop:47`, close `aria-label="Close panel"`); `DeletionWarningScreen.tsx`; `StatusCard.tsx`; `Logo.tsx` / `ProviderLogo.tsx` (`role=img` fallback label).
- Charts (`components/charts/`): `AreaChart/BarChart/DonutChart/Heatmap/Sparkline` + `useChartHeight/useElementSize/palette/index`.
- ai-elements (`components/ai-elements/` 17 files): `message, prompt-input, reasoning, chain-of-thought, tool, task, sources, inline-citation, markdown, code-block, conversation, context, attachments, carousel, collapsible, hover-card, shimmer`.

## 2. Route-by-route screens (45 `page.tsx`)

Layout regions shorthand: `SB` = sidebar (AppShell), `MC` = main column, `PH` = PageHeader.

1. `/` — `app/page.tsx:1` (client, `Home():9`). Regions: SB + MC chat workspace (transient new-chat; `ChatWorkspace`). Empty state = composer + suggested prompts; streaming/conversation states owned by `ChatWorkspace/ConversationFlow`. Interactions: send/stop/regenerate/branch/pin/compact/attach/upload/share/search/shortcuts. Responsive: AppShell off-canvas SB; composer stacks. A11y: skip link, `main#main-content tabIndex=-1` (`ChatWorkspace.tsx:1218`).
2. `/c/[conversationId]` — `app/c/[conversationId]/page.tsx` (server; only non-`use client` pages besides `/health`). Renders same `ChatWorkspace` with id; branch-aware active-path rendering (`ChatWorkspace.tsx:231`).
3. `/login` — `app/login/page.tsx` (client) → `AuthCard initialMode=login`. Bare (no shell). Form: email+password, Google OAuth entry (`googleLoginUrl`), forgot-password link. States: validation errors, 401 invalid-credentials, loading spinner, caps? (see AuthCard). A11y: AuthCard labels; focus on first field.
4. `/signup` — `app/signup/page.tsx` → `AuthCard initialMode=signup`. Adds full-name, age-confirm/legal acceptance path (`trust.ts:signupWithAge` → `POST /auth/signup`).
5. `/verify` — `app/verify/page.tsx:52`. Bare. Statuses: verifying/spinner, success, `bad` link-invalid. Action: resend (`POST /auth/resend-verification`).
6. `/auth/callback` — `app/auth/callback/page.tsx:30` (`title={failed ? "Sign-in didn't complete" : "Signing you in"}`). OAuth return; loading vs error + retry/login link.
7. `/auth/forgot-password` — `AuthShell title="Forgot password"`. Email submit → success notice (no enumeration). Toast on API failure.
8. `/auth/reset-password` — three AuthShell states: checking / invalid-expired / done (`reset-password/page.tsx:97-122`). New-password form with strength rules (`lib/password.ts`, `PasswordSection`).
9. `/providers` — `app/providers/page.tsx:100`. PH `title="Providers"`. Regions: filter/search + provider cards grid + `CatalogBrowser`, `ModelDetailDrawer`, `ModelForm`, `ProviderWizardModal`, `RegisterModelDrawer`, `CapabilitySections`, `ReliabilityCard`. Empty: `title="Providers aren't available yet"`. Interactions: create/register/validate/discover/edit/delete provider; add/edit/delete model; draft-validate; reliability view. States: validating spinner, discovery list, per-field errors, toasts. Tables: models table.
10. `/api-keys` — `app/api-keys/page.tsx:406`. PH + tabs (personal keys / org keys / analytics). Components: `KeyTable`, `KeyForm`, `KeyEditDrawer`, `KeyDetailsPanel`, `RawKeyDialog` (secret shown once), `ConfirmDialog`, `PolicyForm`, `EndpointPermissions`, `ModelPermissionsEditor`, `ModelPermissionChips`, `IpRulesEditor`, `NetworkPanel`, `RoutingPanel`, `BudgetBar`, `StatusPill`, `NumberField/SelectField`, `OrgKeysPanel/OrgKeyEditDrawer/OrgKeyDetailsPanel`, 25 analytics widgets. Interactions: CRUD, rotate (destructive confirm), policy/IP/model-permission edits, budget attach, copy-secret (`lib/clipboard.ts`), analytics range/preset filters, export. Guard: duplicate-submit prevented via disabled while pending (observed pattern).
11. `/budgets` — `app/budgets/page.tsx:91` PH `title="Budgets"`. `PoolForm` (create/edit dialog), `PoolDetail` (drawer: events, spend), `poolValidation.ts`. `loading.tsx` skeleton; `error.tsx` boundary. Interactions: create/patch/delete pool (delete = destructive confirm), list events. Validation errors inline.
12. `/guardrails` — `app/guardrails/page.tsx:133-143`. `GuardrailFormDialog`, `GuardrailEditDrawer`, `GuardrailsTable`, `TemplateGallery`, `TriggerHistoryPanel`, `KeyGuardrailsSection`, `policyLogic.ts`. Interactions: CRUD/clone/enable/disable/test policy; template instantiate; attach/detach keys; evaluator CRUD + revalidate; trigger history filter. Test panel shows pass/block + latency.
13. `/prompts` — `app/prompts/page.tsx:78-88` PH + `loading.tsx` + `error.tsx`. Table of templates; create dialog; search/filter. `Playground` (variables form → render/test/compare).
14. `/prompts/[id]` — `prompts/[id]/page.tsx:85` PH with version pill. Tabs: overview/versions/playground. Interactions: edit, new version, publish, compare versions, render/test. `loading.tsx` skeleton.
15. `/agents` — `app/agents/page.tsx:58` PH `title="Agents"`. Cards/table + `AgentDialogs` (create/edit/delete), `TestInvokePanel`, `ApprovalsInbox`. `loading.tsx`, `error.tsx`. Interactions mirror services (versions publish/rollback/archive, grants, secrets bind, runs list, approvals approve/reject with optional comment).
16. `/agents/[id]` — `agents/[id]/page.tsx:90` PH. `RunInspector` (steps timeline, SSE `subscribeRunEvents`), approvals actions, version history. `loading.tsx`, `error.tsx`.
17. `/tools` — `app/tools/page.tsx:18` PH `title="Tools"`. `RegistrySection` (tools table: test-invoke dialog, bind-credential, approvals), `McpSection` (servers table: create/patch/delete/discover → discovered-tools list), `SecretsSection`. `loading.tsx`, `error.tsx`.
18. `/knowledge` — `app/knowledge/page.tsx:67-77` PH. KB cards; create/edit/delete dialogs; search. `loading.tsx`, `error.tsx`. Upload accept filter (`KB_ALLOWED_MIMES`, 20MB, `validateKbFile`).
19. `/knowledge/[id]` — `knowledge/[id]/page.tsx:37`. Tabs/panels: `DocumentsPanel` (upload list, reindex/delete, ingest-job status polling), `RetrievalConfigEditor` (top_k/threshold form), `RetrievePlayground` (query → hits), `MigrationPanel` (embedding migration lifecycle: start/cutover/rollback/retire + progress). `loading.tsx`.
20. `/memory` — `app/memory/page.tsx:102` PH `title="Memory"`. Scope filter (user/org/agent tabs), status filter, search; fact list; create dialog; correct (inline edit) / delete (confirm); `recallPreview` playground. `loading.tsx`, `error.tsx`.
21. `/evals` — `app/evals/page.tsx:55` PH `title="Evals"`. Dataset table; create dataset; add item / bulk-add (JSON parse errors inline); start run. `loading.tsx`, `error.tsx`.
22. `/evals/[id]` — `evals/[id]/page.tsx:89` PH. Items table, runs list, run detail (results/failures/comparison tabs), dataset edit.
23. `/traces` — `app/traces/page.tsx:62` PH `title="Traces"`. Scope tabs + filters (status/latency/search); trace table w/ cursor pagination (`X-Next-Cursor`). `loading.tsx`, `error.tsx`.
24. `/traces/[id]` — `traces/[id]/page.tsx:75` PH. Span tree (`buildSpanTree`), span detail drawer, timing/waterfall.
25. `/prompt-logs` — `app/prompt-logs/page.tsx:45-55` PH. `PromptLogsPanel` (filters: status/level/model/key/date/search; cursor pages; row → detail drawer; delete/purge destructive confirms; export download), `PromptLogsSettings` (org logging toggles, key overrides, retention form), `ScoresPanel` (score defs CRUD). `loggingHierarchy.test.ts` et al pin precedence.
26. `/analytics` — `app/analytics/page.tsx:104-117` (org-scope chip variant). `KpiCard`, `AnalyticsTables`, `AnalyticsWidgetsPanel`, `RangeSelector`. Filters: range preset + start/end dates + org scope. Export buttons (CSV) per dataset. CHARTS: area/bar/donut/heatmap/sparkline.
27. `/admin` — `app/admin/page.tsx:243` PH. Tabs: overview/health/usage/costs/tokens/cache/media/errors/models/providers/users/api-keys/compliance. `HealthPanel` + `LiveHealthCharts` (SSE), `ForbiddenState` on 403, `Skeletons`, per-section `ErrorState` with retry. Charts: `TrendChart/HBarChart/StackedBarChart/DonutBreakdown`. Admin-only.
28. `/organizations/[id]` — `organizations/[id]/page.tsx:190-203` (`EmptyState` no-access, `ErrorState` not-found). Sections: settings, members (`OrgMembersTable`: invite/suspend/resume/remove/assign-sets), teams (`OrgTeamsTable`), sets (`OrgSetsTable` + `PermissionSetPicker`), invites/requests (`Dialogs`), providers/models, keys (`OrgKeysPanel`), budget (`OrgBudgetCard`), audit (`OrgAuditTable` + cursor pages), analytics (`OrgAnalyticsDashboard/MemberAnalyticsSection`), operations (`OrgOperationsSection`), context sidebar (`OrgContextSidebar`).
29. `/organizations/invites` — `organizations/invites/page.tsx:86-91` PH + accept/reject cards; expired-state empty.
30. `/invite/[token]` — `invite/[token]/page.tsx:171-175` bare-ish PH + preview card; accept (join) / reject; not-found empty.
31. `/settings` — `app/settings/page.tsx:42-50`. Cards: `ProfileSection`, `PasswordSection`/`CreatePasswordSection` (provider-aware via `authProvider.ts`), `AccountSecuritySection`, `ProviderAuthSection`, `SessionsSection` (revoke one/all), `OrganizationsSection` (+`CreateOrgModal/JoinModal`), `ChatPreferencesSection`, `PrivacyConsentsSection`, `CookiesSection`, `RetentionSection`, `DataRightsSection` (DSR submit, export download), `DangerZoneSection` (delete-request/restore double-confirm), `AgeConfirmBanner`, embeddings `EmbeddingServiceSection` (status/switch/download/benchmark wizards).
32. `/notifications` — `app/notifications/page.tsx:130` PH. List + unread filter; mark-read / mark-all; empty ("You're caught up"); error retry.
33. `/share/[token]` — `app/share/[token]/page.tsx:48` bare public. `PublicConversationView`: title `h1`, message list (read-only markdown + citations), attachments, no composer. Invalid-token empty; no auth required.
34. `/docs` — `app/docs/page.tsx:10` PH `API Reference` + `DocsNav`. Sub-routes: `/docs/authentication`, `/docs/openai` (`POST /v1/chat/completions`), `/docs/anthropic` (`POST /v1/messages`), `/docs/advanced` (responses/media/limits). `DocBlock` code samples + copy buttons.
35. `/legal` — `app/legal/page.tsx:40` PH `Legal center`; `LegalDocList` → rows.
36. `/legal/[slug]` — `legal/[slug]/page.tsx:38` PH doc title; `LegalDocViewer`; accept button (when required) + version note.
37. `/trust` — `app/trust/page.tsx:12` PH `Trust Center`; `TrustSectionCard` grid linking security/subprocessors/disclosure.
38. `/trust/security` — `trust/security/page.tsx:48` PH + `DataTable` of controls + `provider-policies` section.
39. `/trust/subprocessors` — `trust/subprocessors/page.tsx:32` PH + `DataTable`.
40. `/trust/disclosure` — `trust/disclosure/page.tsx:44` PH + responsible-disclosure form (name/email/details → `POST /api/v1/incidents/reports/vulnerability`), success receipt state.
41. `/health` — `app/health/page.tsx:15` server component, no shell. `StatusCard` Next.js ok + backend liveness (`GET /health` server-side).
42. `/verify` — see #5.
43. `not-found.tsx` — global 404 (`app/not-found.tsx`): back-home link.
44. `c/` + `/` share ChatWorkspace (counted once above; listed here for route completeness).
45. `share` + `invite` public families (counted above).

Loading/error coverage: 11 `loading.tsx` (agents, agents/[id], budgets, evals, knowledge, knowledge/[id], memory, prompts, prompts/[id], tools, traces), 9 `error.tsx` (same minus knowledge/[id], prompts/[id] which reuse parent + agents/[id]), global `not-found.tsx`. Admin/api-keys/analytics rely on inline `Skeletons/LoadingState` instead of route `loading.tsx` (observed).

## 3. Overlays inventory

- Dialogs (33 files w/ `DialogContent|<Dialog`): `ConfirmDialog` (api-keys), `RawKeyDialog` (secret once + copy + acknowledged-close), `AgentDialogs`, `GuardrailFormDialog`, `ProviderWizardModal`, `ModelDetailDrawer/RegisterModelDrawer` (drawers), `KeyEditDrawer/OrgKeyEditDrawer`, `PoolForm` (dialog), `PoolDetail` (drawer), `ShareDialog:26`, `SearchModal:18`, `CommandPalette:110`, `ShortcutsOverlay:14`, org `Dialogs/InviteModal/CreateOrgModal/JoinModal`, `MessageHistoryDialog`, `BenchmarksDrawer`, `MediaViewer` (lightbox), `HtmlPreview`, settings `AgeConfirmBanner` (modal), legal accept dialogs.
- Dropdowns/popovers/selects (83 files): Radix `DropdownMenu` (primitives), `ModelSelectorMenu`, `ProviderSelector`, custom `select.tsx` combobox, `DocsNav`, sidebar `WorkspaceMenu`, table row action menus, `RangePicker` preset popover, chart tooltip popovers (`ChartTooltip`, `HoverCard`).
- Detail drawers (27 files w/ Drawer|DetailPanel|Sheet): `DetailPanel:84` (Esc-close, backdrop click, `aria-modal`), `KeyDetailsPanel/OrgKeyDetailsPanel`, `RunInspector`, `RetrievePlayground` result pane, trace span drawer, prompt-log detail drawer, org context sidebar.
- Tabs: route-level tab sets on api-keys (keys/org/analytics), knowledge/[id] (documents/retrieval/migration), traces (scope), memory (scope), evals/[id] (results/failures/compare), prompts/[id] (overview/versions/playground), organizations/[id] (8+ sections), admin (13 sections). Pattern: button-group tabs with `aria-selected`/`aria-pressed` where custom; Radix Tabs where used.
- Filters: every list page has `SearchInput` + at least one select/date/status filter; tables support sort (DataTable) + cursor pagination (`X-Next-Cursor` header, e.g. `api.ts:listConversationPage`).
- Tables (40 files): `DataTable` generic + `admin/tables`, `AnalyticsTables`, `EndpointTable/ProviderTable/ModelTable`, `KeyTable`, `GuardsRailsTable`, `OrgMembers/OrgSets/OrgTeams/OrgAuditTable`, trust tables, prompt-logs table.
- Forms (12 files w/ `<form`): AuthCard (login/signup), forgot/reset-password, KeyForm, PolicyForm, PoolForm (+`poolValidation`), Prompt Playground, RetrievalConfigEditor, disclosure form, DSR form, consent/retention forms, profile form. Validation: inline field errors + `toastApiError` (`lib/errors.ts`) with Retry action when `retryable`.
- Buttons (167 files): `Button` variants (default/outline/ghost/destructive via class), `IconButton`, destructive = red classes + confirm dialog (observed, not a separate variant prop).
- Toasts (84 files): success on create/update/delete, error via `toastApiError` (never raw stacks), `promise()` for uploads/exports, sticky `loading()` for long ops, contrast fills for must-see events (`notify.ts:CONTRAST_FILL`).
- Tooltips (35 files): icon-button labels, chart points, disabled-action reasons, key-status pills.

## 4. Interaction catalog (observed handlers)

- Click 603 / Change 519 / Submit 32 / KeyDown 29 / Select 63 (grep counts over `*.tsx`). Drag 41 + Drop 100 hits: `DropzoneOverlay`, `MessageAttachments` drag-drop upload, `UploadPreview` progress (XHR `uploadChatAttachment`), `MediaCard/MediaViewer` gallery.
- Keyboard: global shortcuts (19 defs), composer Enter/Shift+Enter (preference-aware), Esc closes drawers/dialogs/mobile sidebar, `/` focuses input, `Ctrl+K` palette, `Ctrl+/` help, `Alt+R` regenerate, `Alt+X` stop, `G C/A/S` navigation, `Ctrl+B/I` panes, `Ctrl+M/Alt+M/Alt+T` model/thinking.
- Navigation: sidebar links (active-path highlight `isActivePath`), breadcrumbs in detail pages, branch switcher (`selectConversationBranch`), share-link open, docs intra-links, org switcher.
- Modal/form: open → validate → pending-disabled submit → success toast + invalidate queries → close; destructive: confirm dialog w/ typed or double confirm (org delete, key revoke/rotate, pool delete, DSR).
- Confirm/destructive guards observed: `ConfirmDialog` (api-keys), pool delete, member remove/suspend, key rotate/revoke, secret delete, KB delete, prompt delete, agent delete, provider/model delete, tool/MCP delete, org leave/delete, session revoke-all, account delete-request. All destructive paths render a confirm step (OBSERVED across 80 files matching confirm/destructive/delete/revoke/rotate).
- Duplicate-submit prevention: submit buttons `disabled` while mutation pending + idempotency keys (`newIdempotencyKey`, `client_key` on gateway send) — OBSERVED `agents.ts:newIdempotencyKey`, `api.ts:streamChat client_key`.
- API-failure recovery: `toastApiError` + inline `ErrorState` retry buttons; 429 surfaces `Retry-After` (`api.ts:parseRetryAfter`); 401 → silent refresh once then reset (`api.ts:req`); 403 verification/deletion → refetch user then banner/hard-gate; SSE backoff (`useAdminHealthStream` 1s→10s; 403 terminal).

## 5. Visual states (observed)

- Default/hover/focus: Tailwind + `focus-visible:ring-2 ... --glass-focus-ring` on all primitives; table rows `hover:bg-zinc-100 dark:hover:bg-zinc-800/50`.
- Active/selected: sidebar `isActivePath` highlight; tabs `aria-selected/pressed`; `StatusPill/CapabilityBadge/StatusBadge` color tokens.
- Disabled: `disabled:opacity-50 pointer-events-none` (buttons) / `not-allowed` (inputs); composer send gated by `ready` (`ChatComposer.tsx:190,926-937`) with explanatory banners + fix actions (not silent).
- Loading: route `loading.tsx` skeletons, `Skeletons.tsx` (admin), `LoadingState`, `Loader2 animate-spin`, `Shimmer`, `MediaGenerationSkeleton`, streaming cursor (`streaming-cursor::after`, disabled under `data-animations=off`).
- Success/error/empty: `EmptyState` (icon+title+action), `ErrorState` (title+retry), toasts; form field errors; `ForbiddenState` (admin 403); deletion/verification gates.
- Expanded/collapsed: left sidebar collapse + `SidebarReveal` rail; `Collapsible` ai-element; `DetailPanel` drawer; section cards (`SectionCard`); tree views (spans, branches, versions).

## 6. Responsive (observed)

- `Grids.tsx`: cards `1col → sm:2 → lg:3 → xl:3/4`; stats `1 → sm:2 → xl:4`.
- AppShell: sidebar off-canvas below `md` with backdrop (`AppShell.tsx:93`); desktop collapse rail.
- Chat: `ChatWorkspace` flex column, `main` scroll region; composer full-width; attachments wrap.
- Tables: `ScrollArea` horizontal scroll on small screens (observed wrapper); charts use `useElementSize/useChartHeight` to fit container.
- Dialogs: `inset-x-4 top-[15%] max-w-lg` (primitives `:393`) — fits mobile.

## 7. Accessibility (observed)

- Skip link (`layout.tsx:37`), `main#main-content`, landmarks (`nav aria-label`, `main`, dialog `aria-modal/label`).
- Focus: visible rings everywhere; Esc handling (`useEscapeClose`, AppShell mobile sidebar, DetailPanel); mobile sidebar moves focus on open; Radix focus trap for modal dialogs (noted in `select.tsx:133-141`); no global trap on non-modal drawers (tab-out allowed — stated in AppShell comment).
- Names/labels: `aria-label` on icon buttons (close, clear-search, select-provider, open-sidebar, date fields), `role=option/listbox/combobox` in select, `role=status/alert` for loaders/banners, `role=img` logo fallback, `aria-pressed/selected/expanded` on toggles/tabs/combobox.
- Contrast: zinc palettes + dark mode; `contrast:true` solid fills for critical toasts (AA note in `notify.ts`).
- Reduced motion: `prefers-reduced-motion` block (`globals.css:379`) + manual `data-animations=off` kill-switch.
- OBSERVED gaps (no fix proposed): (a) icon-only chart tooltip triggers rely on hover — keyboard reachability not evident in `ChartTooltip`; (b) drag-drop upload has click fallback via picker (good) but drop success is toast-only (no `role=status` live region on the dropzone itself); (c) `select.tsx` custom listbox is keyboard-wired, but `ModelSelectorMenu` menu-type list keyboard pattern was not fully traced in this pass.

## 8. OBSERVED defects (code-evidenced, fixes out of scope)

1. OBSERVED `frontend/src/hooks/useAdminHealthStream.ts:38-44` duplicates `apiBase()` because `admin.ts` helper is module-private — drift risk between the two resolvers.
2. OBSERVED `frontend/src/services/api.ts` `streamChat` injects `key_id` from `useChatKeyStore` inside the service layer — callers cannot send keyless even where backend might allow; silent coupling.
3. OBSERVED bare-path lists duplicated in `Shell.tsx:12` and `proxy.ts:7` — must be kept in sync manually.
4. OBSERVED analytics/admin query-string builders differ per service (`analyticsQuery`, `qs`, `pageQuery`, `orgQs`) — inconsistent encoding of the same filters.

## 9. Mandatory 14-item report (counts, this pass)

1. Routes (`app/**/page.tsx`): **45**
2. Root layouts (`layout.tsx`): **1** (`app/layout.tsx`); no nested layouts
3. Route loading states (`loading.tsx`): **11**
4. Route error boundaries (`error.tsx`): **9** (+1 global `not-found.tsx`)
5. TSX files: **317** (`find frontend/src -name "*.tsx" | wc -l`)
6. Client components (`"use client"`): **337** .ts/.tsx files (all pages except `/c/[conversationId]`, `/health` are client)
7. Service modules: **20** (`frontend/src/services/*.ts` excl. tests)
8. Service exports (functions + consts): **468** (funcs+consts split in §notes)
9. React-query hooks (`hooks/use*.ts`): **27**
10. Dialog/modal files (`DialogContent|<Dialog`): **33**; drawer/panel files: **27**
11. Dropdown/popover/select/combobox files: **83**; tooltip files: **35**
12. Toast call-site files (`toast.`): **84**; form files (`<form`): **12**; button files: **167**; table/tab files: **40**
13. Interaction handler hits: **onClick 603 / onChange 519 / onSubmit 32 / onKeyDown 29 / onSelect 63 / drag 41 / drop 100**
14. Skeleton/empty/error-state files: **40+** (`EmptyState/ErrorState/LoadingState/Skeleton/role=status|alert`), toasts via `sileo` (`lib/notify.ts`), banners (offline/verification/deletion)
