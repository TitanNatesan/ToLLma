# ToLLma — Manual QA Blockers

| ID | Suite | Blocked case | Reason | Classification | Workaround / Residual risk |
|---|---|---|---|---|---|
| BLK-01 | B | Google OAuth login (`Sign in with Google`) | No Google OAuth credentials configured in the local environment (backend returns 422 "google login is not configured"); policy forbids external credentials | `BLOCKED_EXTERNAL_PROVIDER` | Not tested; unit/integration tests cover backend paths |
| BLK-02 | L | Budget enforcement / exhaustion end-to-end via public gateway | Public gateway chat is blocked by DEF-QA-01 (503 spend ledger unreachable before any inference) | `BLOCKED` (by DEF-QA-01) | Budget UI/org budget readable; budget UI editing not exercised; automated tests cover holds/settle/refund |
| BLK-03 | S/U | Worker/dependency outage & restart recovery, graceful network interruption | Shared local services (postgres/valkey/qdrant/embd/ocr/laya) must not be stopped during a live QA session with other users | `BLOCKED` (safety) | Host-reboot recovery was observed earlier in the mission (all 11 containers healthy automatically); automated chaos/fault tests cover units |
| BLK-04 | G | Invalid provider credential failure display | Local mock provider always validates; no failing upstream configured | `NEEDS_INVESTIGATION` | Create a provider pointing at an unreachable URL and validate (bounded, not executed here) |
| BLK-05 | E | Duplicate/invalid invite email validation | Not separately exercised (first invite succeeded; duplicate-pending invite not submitted) | `NEEDS_INVESTIGATION` | Automated E2E covers org-validation negatives |
| BLK-06 | O | Delete KB / document | QA KB kept as evidence fixture; delete buttons present | `NEEDS_INVESTIGATION` | Automated tests cover delete + purge |
| BLK-07 | P | Tool registry / MCP server create + test-invoke | Registry UI renders; creation/test not exercised to avoid external network calls | `NEEDS_INVESTIGATION` | Rust/Python suites cover tool registry + approvals |
| BLK-08 | L | Org budget editing | Org budget section shows "$0 summary"; editing not exercised (no org traffic) | `NEEDS_INVESTIGATION` | Org budget PATCH covered by automated tests |
| BLK-09 | U | Concurrent/double submit idempotency in live UI | Not independently double-clicked against the slow mock | `NEEDS_INVESTIGATION` | Idempotency covered by automated suites (client_key / Idempotency-Key) |
| BLK-10 | A | Responsive viewports via browser MCP | The internal browser MCP has no viewport emulation; mobile-width checks were covered by automated Playwright specs, not manual | `TOOL_LIMITATION` | `frontend/e2e` mobile-width specs (evals, embedding-service, trust hub) pass |
| BLK-11 | O | Native OS file chooser upload | Browser MCP cannot drive the OS file dialog; file was submitted through the page's own `fetch` (same session) and the resulting document/job/retrieval UI was verified | `TOOL_LIMITATION` | Manual drag-drop/chooser path remains unverified |

## Feature availability notes (not defects)

- **Prompt logging** is disabled by default in the environment: `/prompt-logs` shows "Prompt logging is currently disabled — new requests are not being recorded…". Suite prompt-log lifecycle is therefore NOT_APPLICABLE as configured.
- **Org Danger Zone** (Transfer Root / Suspend / Delete Organization) is explicitly marked "not implemented by the backend yet" and disabled → NOT_IMPLEMENTED by design.
- **Vertex AI** platform card is hidden from the provider wizard (no Rust/UI card) → NOT_IMPLEMENTED in the wizard; adapter exists in Python.
- **Python fallback `:8103`** intentionally serves media only; `/v1/chat/completions` 404 is by design after B1 retirement.
- **Rust edge media routes** return 422 not-implemented by design (carved out); Python handlers remain mounted on platform.
- **Live provider / live OpenAI / live admin / branch-fixture E2E** self-skip without credentials (34 skipped in the automated suite).
- **Signup/verify debug token**: verification in local dev required `scripts/mint_verify.py` because no SMTP delivery exists (email log/outbox capture by design).
