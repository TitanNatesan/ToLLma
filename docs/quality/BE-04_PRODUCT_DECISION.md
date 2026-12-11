# BE-04 Product Decision — Eval Execution Semantics (HOLD, fail-closed)

Status: **HOLD — no code change. Fail-closed preserved.**

Scope: eval run execution contract (`target_type` / `target_id` / `input_ref` /
executing model / judge model / permissions / isolation / resource limits /
expected outputs). This doc records the baseline, the unresolved product
questions, recommended alternatives, and the HOLD statement.

Notation: every factual claim cites `path:line`. No secrets in this doc.

## 1. Baseline (read, not executed)

### 1.1 Fail-closed executor seam

- `backend/src/tollms/services/evals/worker.py:17-21` — items carry
  `(input_ref, expected)` but no execution context; the worker never
  fabricates `actual`.
- `backend/src/tollms/services/evals/worker.py:122-128` —
  `default_execute_case` returns `NO_EXECUTOR` for any `target_type`;
  unwired runs fail visibly via `last_error`, never rot as `queued`.
- `backend/tests/test_evals_worker_p1.py:194-205` — asserts the default
  executor fails closed (`NO_EXECUTOR` on every case).
- `backend/src/tollms/services/evals/runner.py:61-69` — `run_eval`
  takes `(store, execute_case, run_id, dataset_id, target_type, target_id)`;
  no model / judge / limits parameters.
- `backend/src/tollms/services/evals/runner.py:72-75` — unknown
  `target_type` raises `ValueError`.
- `backend/src/tollms/services/evals/metrics.py:8-19` — nine
  `TARGET_TYPES`; DB CHECK stores all nine
  (`backend/src/tollms/models/evals.py:91-97`,
  `backend/src/tollms/services/evals/worker.py:535-539`).
- `backend/src/tollms/services/evals/metrics.py:36-64` — `score_case`
  supports `exact | contains | gte | judge`; `judge` consumes a
  caller-supplied `{score, passed}` and never fabricates one
  (`metrics.py:57-64`); unknown shapes fail closed (`score 0`).

### 1.2 Run / dataset shape

- `backend/src/tollms/api/evals/schemas.py:62-67` — `RunCreate` carries
  `target_type: TargetType`, `target_id: str`, `model_id: str | None`.
- `backend/src/tollms/api/evals/service.py:145-156` — `create_run`
  signature is `(dataset_id, target_type, target_id)`; no `model_id`
  column is written.
- `backend/src/tollms/api/evals/service.py:301-337` — `start_run`
  validates `target_type` (`check_target`), resolves dataset scope,
  inserts `queued`, then either returns (worker path) or executes inline;
  `data.model_id` is accepted by the schema but never passed to
  `create_run` / `run_eval` (silent drop — see §2.2).
- `backend/src/tollms/models/evals.py:67-83` — `EvalItem` is
  `(dataset_id, input_ref: Text, expected: JSONB)`; docstring says
  "input pointer (never blobs)".
- `backend/src/tollms/models/evals.py:86-117` — `EvalRun` header is
  `(dataset_id, target_type, target_id, status, aggregate, attempts,
  last_error)`; no model / judge / limits columns.
- `TOLLMA_V2_DATABASE_ERD.md:667-676` (§28) — `input_ref` is a pointer
  (PromptLog id, fixture key, or inline small text — NOT large blobs).
- `TOLLMA_V2_DATABASE_ERD.md:678-692` (§29) — run header + `Score` sink
  (`scores.py:21` anchor at `TOLLMA_V2_DATABASE_ERD.md:20`).
- `TOLLMA_V2_DATABASE_ERD.md:805` — zero-retention rule: eval
  `input_ref` must be a pointer, never inline text, on zero-retention
  scopes.
- `backend/src/tollms/api/evals/router.py:115-125` — `POST
  /datasets/{dataset_id}/runs` returns `202 RunQueued(run_id, status)`.

### 1.3 Confused-deputy gate (exists, unrelated to model choice)

- `backend/src/tollms/services/evals/worker.py:207-221` — comment:
  worker runs with ambient service privileges; every claimed run is
  authorized before any executor fires.
- `backend/src/tollms/services/evals/worker.py:441-491` —
  `authorize_target` fail-closed predicate per `target_type`
  (`agent_version` grant check; `prompt_version` / `retrieval_*` /
  `tool_execution` same-scope; `embedding_quality` / `guardrail`
  owner-or-visible with platform-visible; `model_behavior` /
  `ocr_quality` always deny — no resolvable owner scope).
- `backend/src/tollms/services/evals/worker.py:494-501` — `_deny`
  fails deputy-denied runs loudly (deterministic, no retry, executor
  never fires).
- `backend/tests/test_evals_worker_p1.py:240-259` — cross-owner agent
  target never executes.

### 1.4 PromptLog / model refs (context, not eval execution)

- `backend/src/tollms/models/prompt_logging.py:137-142` — `PromptLog`
  is the append-only ledger.
- `backend/src/tollms/models/prompt_logging.py:193-195` —
  `model_id UUID FK → models.id`.
- `backend/src/tollms/services/prompt_logging/capture.py:36-68`
  (`build_row_kwargs`) and `:111-112` — bodies Fernet-encrypted only
  when the capture flags allow; metadata persists regardless.
- `backend/src/tollms/models/registered_model.py:146` — repository
  hand-entered note (user overrides live here, not eval pins).
- `backend/src/tollms/api/evals/internal.py:43-68` —
  `GuardrailEvalRequest` carries `provider_id / model_id` for the
  guardrail-eval seam; this is the guardrail endpoint contract, not the
  eval-run execution contract.

### 1.5 UI model-override promise (currently unhonored)

- `frontend/src/app/evals/[id]/page.tsx:754-783` — `StartRunDialog`
  collects `targetType`, `targetId`, `modelId` and posts
  `{target_type, target_id, model_id: modelId.trim() || null}`.
- `frontend/src/app/evals/[id]/page.tsx:819-827` — "Model ID (optional)"
  input with placeholder "Override model for this run"
  (`data-testid="eval-model-id"`).
- Backend drops it (§1.2): schema accepts, service ignores, table has
  no column, runner/executor never receive it. The UI promise has no
  backend effect today.

## 2. Unresolved product questions

### 2.1 `input_ref` semantics per `target_type` — UNRESOLVED

Known: `input_ref: TEXT` pointer discipline
(`models/evals.py:67-81`; ERD §28; zero-retention pointer-only rule
ERD §28 cross-cutting `TOLLMA_V2_DATABASE_ERD.md:805`).

Unresolved: no per-`target_type` resolver exists. `list_items`
(`service.py:136-141`, `worker.py:69-73`) selects the raw string;
`run_eval` (`runner.py:80-82`) hands the whole `item` dict to
`execute_case(target_type, target_id, item)` opaquely. Open per type:

- `prompt_version` / `agent_version`: PromptLog id? conversation /
  generation id? fixture key? inline small text? Who resolves it and
  under whose scope (zero-retention pointer-only)?
- `retrieval_config` / `retrieval_quality`: KB query text vs stored
  query id? Expected shape (doc ids? chunk ids? recall threshold?) is
  not defined per type.
- `model_behavior`: which model under test — `target_id`, dropped
  `model_id`, or something else entirely?
- `tool_execution`: tool args live where? (`tool_invocations` stores
  `args_hash` only per ERD §23 — full args cannot come from there.)
- `ocr_quality`: document / page / fixture reference format?
- `embedding_quality`: corpus + query-set reference format?
- `guardrail`: policy input text vs log reference? Redaction boundary?

No code answers these; any executor built today would have to invent
them. That invention is the product decision.

### 2.2 Executing model — UNRESOLVED (UI promises, backend drops)

- Schema accepts `model_id` (`schemas.py:67`); UI sends it
  (`page.tsx:767-773`, `:819-827`); service/table/runner ignore it
  (`service.py:145-156,301-337`; `models/evals.py:106-117`;
  `runner.py:61-69`).
- Unresolved: is `model_id` the model under test (for `model_behavior`),
  an override of the version-pinned model (for `prompt_version` /
  `agent_version`), the embedding model (for `embedding_quality` /
  `retrieval_*`), or meaningless for some types? Optional vs required?
  Free-form string vs registry FK? Who validates it resolves, and under
  whose credentials / budget? Today the honest answer is "no effect" —
  the product must choose between honoring it (with a defined semantic
  per type) and removing it.

### 2.3 Judge model — UNRESOLVED

- `metrics.py:57-64` — `judge` match consumes caller-supplied
  `{score, passed}`; the scorer never calls a model.
- Unresolved: which model judges, with what prompt / params / threshold
  mapping, under whose identity / budget / retention scope, and where
  its own PromptLog / cost lands. There is no judge-model config, no
  default, and no Product decision to add one. Any "LLM-judge" eval
  today is caller-asserted, not model-judged.

### 2.4 Permissions / isolation — PARTIALLY RESOLVED, remainder UNRESOLVED

Resolved: dataset scope (XOR owner, 404 oracle — `service.py:239-251`;
`models/evals.py:31-50`), run↔dataset join scoping
(`service.py:158-186`), worker confused-deputy gate (§1.3).

Unresolved for real execution:

- Under whose credentials / key / quota does the executing model call
  run (caller's key? run-owner scope? a dedicated eval identity?)?
- Does execution respect the same `runner` grants + visibility rules
  as interactive invoke, or a narrower eval-only grant?
- Zero-retention / `allow_store` interaction: may execution write new
  PromptLog bodies, or must it stay ref-only on those scopes?
- Secret access during eval tool execution: `secret_access_events`
  purpose taxonomy has no eval action today (ERD §22d lists
  `tool_call | test_invoke | mcp_discover`).

### 2.5 Resource limits — UNRESOLVED

- Exists: `MAX_ATTEMPTS = 3`, `RECOVERY_AFTER_S = 3600`,
  `WORKER_CLAIM_LIMIT = 10` (`worker.py:49-51`); idempotency/claim
  safety (`worker.py:179-204`; `reclaim_stalled` `:131-176`).
- Agent versions carry `execution_limits`
  (`TOLLMA_V2_DATABASE_ERD.md:306-310`); budget pools/holds mirror
  reservations (`TOLLMA_V2_DATABASE_ERD.md:694-745`).
- Unresolved for evals: no per-run / per-case timeout, token cap, cost
  cap, concurrency cap, or dataset-size cap (`MAX_BULK_ITEMS = 500`
  bounds item upload, `service.py:33,278-288`; `MAX_EMBEDDED_CASES =
  500` bounds the embedded aggregate, `runner.py:44-58` — neither is an
  execution budget). Who pays and what stops a runaway eval is undecided.

### 2.6 Expected outputs — UNRESOLVED per `target_type`

- Generic assertion shapes exist (`metrics.py:36-64`: exact / contains
  / gte / judge).
- Unresolved: what `expected` means per type (generation text?
  structured output? retrieved doc/chunk set? tool call + args?
  OCR text? embedding similarity threshold? guardrail verdict?),
  schema validation per type, and who owns the goldens' retention /
  redaction (bodies vs pointers on zero-retention scopes).

## 3. Recommended alternatives (product picks one; engineering holds until then)

### Option A — Keep HOLD, make the UI honest (recommended, smallest diff)

- Keep `NO_EXECUTOR` fail-closed; no executor, no model wiring.
- Either remove the `model_id` field from `StartRunDialog`
  (`page.tsx:819-827`) and from `RunCreate` (`schemas.py:67`), or keep
  the field and reject non-null with `422` + actionable message until
  BE-04 is decided (never silently drop again).
- Document `input_ref` as an opaque string passed through to the future
  executor (today: stored, listed, scored only via injected executors
  in tests).
- Tradeoffs: + zero execution risk, preserves fail-closed, kills the
  false override promise. − evals stay non-executing for real models;
  no judge capability.

### Option B — Define a minimal explicit execution contract (real scope)

- Decide per-`target_type`: `input_ref` resolver, executing-model
  source (`target_id` vs required `model_id` registry FK), judge-model
  pin (or "no LLM-judge in v1"), credential/budget identity, per-run
  timeout + cost cap, `expected` JSON-Schema per type, redaction /
  retention rules (pointer-only where required).
- Persist the decided pins on `eval_runs` (migration + CHECKs), thread
  them through `create_run → run_eval → execute_case`, audit secret
  access with an eval purpose.
- Tradeoffs: + real, bounded eval execution. − largest scope: schema
  migration, per-type resolvers, budget/secret integration, new tests.
  Do not start without product sign-off on every §2 bullet.

### Option C — Park execution, keep evals as scored-record store

- Formalize current reality: runs are queued/inline-scored records over
  caller-supplied outcomes (tests, offline harnesses); the worker stays
  `NO_EXECUTOR` by product choice, not by accident.
- Gate the Start-Run UI as experimental / admin-only; keep the
  confused-deputy + 404-oracle gates as-is.
- Tradeoffs: + honest, minimal. − same capability gap as A, plus ongoing
  UI maintenance for a parked surface.

## 4. HOLD statement

BE-04 is **HELD**. The fail-closed posture is preserved: unwired runs
fail visibly with `NO_EXECUTOR` (`worker.py:122-128`) instead of
fabricating results, unknown types raise (`runner.py:72-75`,
`worker.py:535-539`), deputy-denied targets fail without executing
(`worker.py:494-501`), and judge verdicts are never synthesized
(`metrics.py:57-64`). **No code change** is made by this doc. Product
must resolve §2 (input_ref per type, executing model, judge model,
permissions/isolation, resource limits, expected outputs) and select a
§3 option before any executor, model pin, or budget wiring lands.
