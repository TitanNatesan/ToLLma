# Questions for User (V2 campaign)

None yet. Security/tenant/credential decisions will be recorded here, not guessed.

## Q1 (2026-11-09) — Approval-resume execution gap
Context: approving a parked high-risk tool call resumes via a fresh `run_loop` re-prompt, but call args persist only as `args_hash` (privacy rule), so the runtime cannot re-execute the approved call. A model re-issuing the identical call parks AGAIN (no already-approved check); the parked step was pre-marked `succeeded` with no output/cost.
Why it matters: production approval flows either stall (re-park loop) or misreport history (succeeded-without-output). Fixing changes executor semantics pinned by many suites.
Options: (a) persist approved call args encrypted, re-execute once post-approval (privacy cost, ERD change); (b) already-approved check: identical call within run window skips the gate and executes (replay-risk window); (c) status quo: resume re-prompts, approvers know re-issue re-parks (document + UI hint).
Recommendation: (c) now + (a) designed later — smallest risk, no privacy regression.
Impact if unanswered: approval flows marked VERIFIED-as-workflow with documented limitation; production reliance discouraged (see PRODUCTION_READINESS_REPORT condition 4).
