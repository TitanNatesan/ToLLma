# ToLLma — Manual QA UX Report

Scope: usability, visual consistency, feedback, and accessibility observations from manual browser walks (desktop viewport). No redesign was performed.

## Strengths observed

- Coherent dark visual system across auth, workspace, org, admin, guardrails, knowledge, and chat pages; consistent card/table/empty-state patterns and clear primary actions (green accent).
- Meaningful empty states with next-step CTAs everywhere tested (chat "Start a conversation", providers "Select a provider", teams "No teams", knowledge "No knowledge bases yet", evals, prompts, memory, agents).
- Clear inline validation and feedback: native required/minlength, disabled Save when unchanged or invalid, toasts with specific outcomes ("Organization Created — You Are The Root.", "Team Permission Sets Updated.", "Member Removed.", "Branch Created", "Retrieved 1 Citation.", `"Prompt Injection Guard" Enabled.`).
- Strong dialog ergonomics: wizard progress labels ("Step 2 of 4"), review-before-create steps for team/invite/agent-publish, explicit confirmation dialogs for suspend/remove/delete, "unavailable — not implemented by the backend yet" honesty on Danger Zone.
- Guardrail block UX is excellent: message row shows the reason inline ("Blocked: guardrail_blocked: Prompt Injection Guard: prompt_injection") with "Show full reason".
- Credential UX: raw API key shown once with copy/download + explicit acknowledgement gate; masked prefix icons everywhere else; provider detail shows only `base_url`.
- Auth page polish and copy ("httpOnly session cookies, refreshed silently"), legal links in footer.
- Command palette (Ctrl+K) works with grouped actions and Go-to; sidebar collapse/expand; light/dark toggle; workspace menu with identity header.
- Headers expose context: model, provider badge, key scope chip, token count, cost, latency.

## Issues and observations

| ID | Severity | Finding | Steps | Evidence |
|---|---|---|---|---|
| UX-01 | P2 (DEF-QA-02) | Success toast overlaps the wizard footer "Next"; clicking Next during the toast dismisses the modal (loses validation step) | Validate credentials → click Next immediately | G03; G-providers/G02-validation-success.jpg |
| UX-02 | P3 (DEF-QA-04) | KB short text upload fails with OCR-flavored message "no page images and no sufficient native text" — confusing for a `.txt` | Upload 180-byte .txt | O-knowledge-bases/O02-kb-document-failed-short.jpg |
| UX-03 | P3 (DEF-QA-05) | KB creation asks for an "Embedding model ID" UUID with no picker; on a fresh install the registry is empty and the provider card only tells you to POST to /api/v1/embedding-models | Knowledge → New knowledge base | O-knowledge-bases/O01-new-kb-dialog.jpg |
| UX-04 | P3 (DEF-QA-06) | Duplicate org names allowed; two cards look identical except tiny truncated slug | Create org twice with same name | C-organizations/C02-org-created.jpg |
| UX-05 | P4 (DEF-QA-10) | Stale org entry in sidebar for a suspended member while page says "Organization not found" | Suspend member → member opens org URL | E-users/E05-suspended-org-denied.jpg |
| UX-06 | P4 | Analytics CSV export filename shows UTC-date of local range start (`tollma-summary-20261130.csv` for "Dec 1 – Dec 15") | Export CSV | M-analytics/M01 |
| UX-07 | P4 | Agent "Test invoke" error text is developer-facing ("model_call seam is required (gateway or test fake)") and the run stays "queued" forever | Agents → Test invoke | P-agents-tools/P03-agent-test-invoke-seam-error.jpg |
| UX-08 | Observation | "Peak usage window" insight shows user-local time on the page ("Tuesday around 00:00") vs UTC in API ("Monday around 19:00") — consistent with timezone-localized UI but could confuse | Compare insight vs API | M01 |
| UX-09 | Observation | Provider detail after registration says "No discovered models yet — click Refresh models" even though 2 models were just registered from the wizard's discovery; discovery cache is not carried over | Provider detail after wizard | G-providers/G03-provider-detail-masked.jpg |
| UX-10 | Observation | The model selector groups identical models under each key ("Primary key", "QA_MANUAL_KEY…"); helpful for key scoping but repeats rows | Chat model selector | — |
| UX-11 | Observation | Repeated `404` console errors from `/active-generation` (DEF-QA-08) are invisible to users but pollute error telemetry | Any conversation load | — |
| UX-12 | Observation | Member drawer usage showed "Detailed breakdowns are unavailable for this range — totals only." with Retry for a zero-usage member — could look like an error on an empty account | Members → View member | — |

## Accessibility / responsiveness (partial)

- Keyboard: Ctrl+K palette works, Esc closes dialogs/menus, focus management in dialogs observed (focus lands on first field; confirm buttons reachable).
- Form labels and alert roles present; buttons have accessible names (e.g., "Stop generating", "Copy key prefix for …"); the drawer member combobox exposes listbox/option roles.
- Responsive viewport emulation is not available in the internal browser MCP (A13): mobile/tablet layouts were **not** manually verified in this pass; automated Playwright specs at mobile widths pass for several pages (evals, embedding service, trust hub). Full responsive audit remains open.

## Recommendations (non-blocking, no redesign)

1. Fix toast stacking/placement while dialogs are open (UX-01).
2. Route native text formats away from OCR and surface a plain "too short to index" message if a minimum is required (UX-02).
3. Add an embedding-model picker (platform default) to KB creation (UX-03).
4. Surface the org slug in the switcher or reject duplicate names (UX-04).
5. Clear org context on 404/403 (UX-05).
6. Make active-generation "none" a 200/`null` response (UX-11 → DEF-QA-08).
7. Wire the session test-invoke to the gateway model call and fail the run synchronously with user-friendly text if the seam is missing (UX-07 → DEF-QA-03).
