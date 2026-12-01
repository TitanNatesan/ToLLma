/**
 * Evals API client (`/api/v1/evals/*`).
 *
 * Mirrors TOLLMA_V2_API_CONTRACTS.md §10 exactly: datasets own items; runs
 * target a prompt/agent/retrieval version and execute async (202 + queued);
 * per-item scores land in EXISTS `Score` (experiment_id = run id) and the
 * run read carries the aggregate. Drill-down reads the existing scores API.
 *
 * Authz is server-owned (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken, useAuthStore } from "@/store/auth";

export const EVALS_BASE = "/api/v1/evals";

/** Backend-validated run target types (live RunCreate enum). */
export const EVAL_TARGET_TYPES = [
  "prompt_version",
  "agent_version",
  "retrieval_config",
  "model_behavior",
  "tool_execution",
  "ocr_quality",
  "retrieval_quality",
  "embedding_quality",
  "guardrail",
] as const;
export type EvalTargetType = (typeof EVAL_TARGET_TYPES)[number];

export const EVAL_RUN_STATUSES = ["queued", "running", "succeeded", "failed"] as const;
export type EvalRunStatus = (typeof EVAL_RUN_STATUSES)[number] | string;

export interface EvalDataset {
  id: string;
  name: string;
  owner_org_id: string | null;
  item_count: number | null;
  created_at: string;
  updated_at: string;
}

export interface EvalDatasetCreateInput {
  name: string;
  owner_org_id?: string | null;
}

export interface EvalItem {
  id: string;
  dataset_id: string;
  input_ref: string;
  /** Structured expectation (EvalItemRead.expected is a required object). */
  expected: Record<string, unknown> | null;
  created_at: string;
}

export interface EvalItemInput {
  input_ref: string;
  expected: Record<string, unknown>;
}

export interface EvalRunAggregate {
  pass_rate: number | null;
  avg_score: number | null;
  n: number;
}

export interface EvalRun {
  id: string;
  dataset_id: string;
  target_type: string;
  target_id: string;
  model_id: string | null;
  status: string;
  aggregate: EvalRunAggregate | null;
  created_at: string;
  finished_at: string | null;
}

export interface EvalRunCreateInput {
  target_type: EvalTargetType | string;
  target_id: string;
  model_id?: string | null;
}

export interface EvalList<T> {
  items: T[];
  nextCursor: string | null;
}

function asString(v: unknown): string | null {
  return typeof v === "string" ? v : null;
}

function asNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function asRecord(v: unknown): Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};
}

/** Normalize one dataset row. Never throws (null when unreadable). */
export function normalizeDataset(raw: unknown): EvalDataset | null {
  const r = asRecord(raw);
  const id = asString(r.id);
  if (!id) return null;
  return {
    id,
    name: asString(r.name) ?? "",
    owner_org_id: asString(r.owner_org_id),
    item_count: asNumber(r.item_count),
    created_at: asString(r.created_at) ?? "",
    updated_at: asString(r.updated_at) ?? "",
  };
}

/** Normalize one item row. Never throws (null when unreadable). */
export function normalizeItem(raw: unknown, datasetId = ""): EvalItem | null {
  const r = asRecord(raw);
  const id = asString(r.id);
  if (!id) return null;
  const expected = r.expected;
  return {
    id,
    dataset_id: asString(r.dataset_id) ?? datasetId,
    input_ref: asString(r.input_ref) ?? "",
    expected:
      expected !== null && typeof expected === "object" && !Array.isArray(expected)
        ? (expected as Record<string, unknown>)
        : null,
    created_at: asString(r.created_at) ?? "",
  };
}

/** Parse an `expected` textarea value: must be a JSON object (EvalItemCreate). */
export function parseExpected(raw: string): { expected: Record<string, unknown> | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { expected: null, error: "Expected is required." };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { expected: null, error: "Expected must be valid JSON." };
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return { expected: null, error: "Expected must be a JSON object." };
  }
  return { expected: parsed as Record<string, unknown>, error: null };
}

function normalizeAggregate(raw: unknown): EvalRunAggregate | null {
  const r = asRecord(raw);
  if (Object.keys(r).length === 0) return null;
  return {
    pass_rate: asNumber(r.pass_rate),
    avg_score: asNumber(r.avg_score),
    n: asNumber(r.n) ?? 0,
  };
}

/** Normalize one run row (aggregate optional — queued runs have none yet). Never throws. */
export function normalizeRun(raw: unknown, datasetId = ""): EvalRun | null {
  const r = asRecord(raw);
  const id = asString(r.run_id) ?? asString(r.id);
  if (!id) return null;
  return {
    id,
    dataset_id: asString(r.dataset_id) ?? datasetId,
    target_type: asString(r.target_type) ?? "",
    target_id: asString(r.target_id) ?? "",
    model_id: asString(r.model_id),
    status: asString(r.status) ?? "unknown",
    aggregate: normalizeAggregate(r.aggregate),
    created_at: asString(r.created_at) ?? "",
    finished_at: asString(r.finished_at),
  };
}

/**
 * Parse the bulk-add textarea: a JSON array of `{input_ref, expected}` (≤500,
 * EvalItemBulkCreate). Each `expected` must be an object. Never throws.
 */
export function parseBulkItems(raw: string): { items: EvalItemInput[]; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { items: [], error: "Paste a JSON array first." };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { items: [], error: "Must be valid JSON." };
  }
  if (!Array.isArray(parsed)) return { items: [], error: "Must be a JSON array." };
  if (parsed.length === 0) return { items: [], error: "Array is empty." };
  if (parsed.length > 500) return { items: [], error: "Bulk add is limited to 500 items." };
  const items: EvalItemInput[] = [];
  for (let i = 0; i < parsed.length; i++) {
    const r = asRecord(parsed[i]);
    const inputRef = asString(r.input_ref);
    if (!inputRef) return { items: [], error: `Item ${i + 1}: missing input_ref.` };
    const expected = r.expected;
    if (expected === null || typeof expected !== "object" || Array.isArray(expected)) {
      return { items: [], error: `Item ${i + 1}: expected must be a JSON object.` };
    }
    items.push({ input_ref: inputRef, expected: expected as Record<string, unknown> });
  }
  return { items, error: null };
}

/** Terminal run statuses stop polling; queued/running keep polling. */
export function isEvalRunTerminal(status: string | undefined): boolean {
  return status === "succeeded" || status === "failed";
}

export function isEvalStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no eval routes yet (or the row is oracle-hidden). */
export function isEvalUnavailable(error: unknown): boolean {
  return isEvalStatus(error, 404);
}

function pageQuery(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === "") continue;
    q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/**
 * Paged read with explicit token injection (primitives in, items out).
 * Defaults to the auth-store getter; pass `token: null` to force anonymous.
 */
async function listPaged<T>(
  path: string,
  normalize: (raw: unknown) => T | null,
  opts?: { token?: string | null; signal?: AbortSignal },
): Promise<EvalList<T>> {
  const headers = new Headers();
  const token = opts?.token ?? getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(apiUrl(path), {
    cache: "no-store",
    credentials: "include",
    headers,
    signal: opts?.signal,
  });
  if (res.status === 401) useAuthStore.getState().reset();
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    let data: unknown = body;
    try {
      data = JSON.parse(body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, res.statusText, data, `GET ${path} -> ${res.status}`);
  }
  const payload: unknown = await res.json().catch(() => []);
  const envelope = asRecord(payload);
  const raw = Array.isArray(payload) ? payload : Array.isArray(envelope.items) ? envelope.items : [];
  const items = (raw as unknown[]).map(normalize).filter((t): t is T => t !== null);
  const bodyCursor = Array.isArray(payload)
    ? null
    : (asString(envelope.nextCursor) ?? asString(envelope.next_cursor));
  return { items, nextCursor: res.headers.get("X-Next-Cursor") || bodyCursor || null };
}

/** Token/signal injection for paged reads. Omitted → auth-store fallback. */
export interface ListOpts {
  token?: string | null;
  signal?: AbortSignal;
}

export function getEvalDataset(datasetId: string): Promise<EvalDataset> {
  return apiRequest<EvalDataset>(`${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}`);
}

export function listEvalDatasets(params: { org_id?: string | null; limit?: number } & ListOpts = {}) {
  return listPaged<EvalDataset>(
    `${EVALS_BASE}/datasets${pageQuery({ org_id: params.org_id ?? undefined, limit: params.limit ?? 50 })}`,
    normalizeDataset,
    params,
  );
}

export async function createEvalDataset(body: EvalDatasetCreateInput): Promise<EvalDataset> {
  const raw = await apiRequest<unknown>(`${EVALS_BASE}/datasets`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  const dataset = normalizeDataset(raw);
  if (!dataset) throw new Error("The server returned an unreadable dataset.");
  return dataset;
}

export function listEvalItems(datasetId: string, params: { org_id?: string | null } & ListOpts = {}) {
  return listPaged<EvalItem>(
    `${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}/items${pageQuery({ org_id: params.org_id ?? undefined })}`,
    (raw) => normalizeItem(raw, datasetId),
    params,
  );
}

/** Single item add (`{input_ref, expected}`). */
export async function addEvalItem(datasetId: string, body: EvalItemInput): Promise<EvalItem> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}/items`,
    { method: "POST", body: JSON.stringify(body) },
  );
  // Single-add may return the EvalItemList envelope; unwrap like the bulk helper.
  const list = Array.isArray(raw) ? raw : asRecord(raw).items;
  const single = Array.isArray(list) ? list[0] : raw;
  const item = normalizeItem(single, datasetId);
  if (!item) throw new Error("The server returned an unreadable item.");
  return item;
}

/** Bulk item add (`{items: [...]}` ≤ 500). Returns the created rows. */
export async function addEvalItemsBulk(datasetId: string, items: EvalItemInput[]): Promise<EvalItem[]> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}/items`,
    { method: "POST", body: JSON.stringify({ items }) },
  );
  const list = Array.isArray(raw) ? raw : asRecord(raw).items;
  if (!Array.isArray(list)) throw new Error("The server returned an unreadable item list.");
  return (list as unknown[]).map((r) => normalizeItem(r, datasetId)).filter((t): t is EvalItem => t !== null);
}

export function listEvalRuns(datasetId: string, params: { org_id?: string | null; limit?: number } & ListOpts = {}) {
  return listPaged<EvalRun>(
    `${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}/runs${pageQuery({ org_id: params.org_id ?? undefined, limit: params.limit ?? 50 })}`,
    (raw) => normalizeRun(raw, datasetId),
    params,
  );
}

/** Start an async run (202 `{run_id, status: queued}`). */
export async function startEvalRun(datasetId: string, body: EvalRunCreateInput): Promise<EvalRun> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/datasets/${encodeURIComponent(datasetId)}/runs`,
    { method: "POST", body: JSON.stringify(body) },
  );
  const run = normalizeRun(raw, datasetId);
  if (!run) throw new Error("The server returned an unreadable run.");
  return run;
}

export async function getEvalRun(runId: string): Promise<EvalRun> {
  const raw = await apiRequest<unknown>(`${EVALS_BASE}/runs/${encodeURIComponent(runId)}`);
  return normalizeRun(raw) ?? Promise.reject(new Error("The server returned an unreadable run."));
}

/**
 * Per-item case results (GET runs/{id}/results → ResultList).
 * `trace_id` is a pointer ref — result bodies are never inlined.
 */
export interface CaseResult {
  item_id: string | null;
  passed: boolean;
  score: number;
  error_code: string | null;
  latency_ms: number | null;
  trace_id: string | null;
}

export interface RunResults {
  run_id: string;
  items: CaseResult[];
  aggregate: EvalRunAggregate | null;
}

/** Failure analysis (GET runs/{id}/failures → FailureAnalysisRead). */
export interface FailureAnalysis {
  run_id: string;
  total: number;
  by_code: Record<string, number>;
  examples: Record<string, (string | null)[]>;
}

/** Run comparison (GET runs/compare → ComparisonRead). */
export interface RunComparison {
  base_run_id: string;
  candidate_run_id: string;
  delta_pass_rate: number;
  delta_avg_score: number;
  verdict: string;
  flips: Record<string, unknown>[] | null;
  n_flips: number | null;
}

/** Normalize one case result row. Never throws (null when unreadable). */
export function normalizeCaseResult(raw: unknown): CaseResult | null {
  const r = asRecord(raw);
  if (typeof r.passed !== "boolean") return null;
  return {
    item_id: asString(r.item_id),
    passed: r.passed,
    score: asNumber(r.score) ?? 0,
    error_code: asString(r.error_code),
    latency_ms: asNumber(r.latency_ms),
    trace_id: asString(r.trace_id),
  };
}

/** Normalize the results payload (`{run_id, items, aggregate}`). Never throws. */
export function normalizeRunResults(raw: unknown): RunResults | null {
  const r = asRecord(raw);
  const runId = asString(r.run_id);
  if (!runId || !Array.isArray(r.items)) return null;
  return {
    run_id: runId,
    items: (r.items as unknown[])
      .map(normalizeCaseResult)
      .filter((c): c is CaseResult => c !== null),
    aggregate: normalizeAggregate(r.aggregate),
  };
}

/** Normalize the failure-analysis payload. Never throws (null when unreadable). */
export function normalizeFailureAnalysis(raw: unknown): FailureAnalysis | null {
  const r = asRecord(raw);
  const runId = asString(r.run_id);
  if (!runId) return null;
  const byCode: Record<string, number> = {};
  for (const [k, v] of Object.entries(asRecord(r.by_code))) {
    if (typeof v === "number") byCode[k] = v;
  }
  const examples: Record<string, (string | null)[]> = {};
  for (const [k, v] of Object.entries(asRecord(r.examples))) {
    if (Array.isArray(v)) {
      examples[k] = v.filter((x): x is string | null => typeof x === "string" || x === null);
    }
  }
  return {
    run_id: runId,
    total: asNumber(r.total) ?? 0,
    by_code: byCode,
    examples,
  };
}

/** Normalize the comparison payload. Never throws (null when unreadable). */
export function normalizeRunComparison(raw: unknown): RunComparison | null {
  const r = asRecord(raw);
  const baseId = asString(r.base_run_id);
  const candidateId = asString(r.candidate_run_id);
  if (!baseId || !candidateId) return null;
  return {
    base_run_id: baseId,
    candidate_run_id: candidateId,
    delta_pass_rate: asNumber(r.delta_pass_rate) ?? 0,
    delta_avg_score: asNumber(r.delta_avg_score) ?? 0,
    verdict: asString(r.verdict) ?? "",
    flips: Array.isArray(r.flips) ? (r.flips as Record<string, unknown>[]) : null,
    n_flips: asNumber(r.n_flips),
  };
}

/**
 * Per-item case results for comparison + failure drill-down.
 * `org_id` rides the query string when provided.
 */
export async function getEvalRunResults(runId: string, orgId?: string | null): Promise<RunResults> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/runs/${encodeURIComponent(runId)}/results${pageQuery({ org_id: orgId ?? undefined })}`,
  );
  const results = normalizeRunResults(raw);
  if (!results) throw new Error("The server returned unreadable run results.");
  return results;
}

/** Failure analysis for a run (error-code histogram + examples). */
export async function getEvalRunFailures(
  runId: string,
  orgId?: string | null,
): Promise<FailureAnalysis> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/runs/${encodeURIComponent(runId)}/failures${pageQuery({ org_id: orgId ?? undefined })}`,
  );
  const analysis = normalizeFailureAnalysis(raw);
  if (!analysis) throw new Error("The server returned unreadable failure analysis.");
  return analysis;
}

/** Compare two runs (base vs candidate): deltas, verdict, per-item flips. */
export async function compareEvalRuns(
  baseId: string,
  candidateId: string,
  orgId?: string | null,
): Promise<RunComparison> {
  const raw = await apiRequest<unknown>(
    `${EVALS_BASE}/runs/compare${pageQuery({ base_id: baseId, candidate_id: candidateId, org_id: orgId ?? undefined })}`,
  );
  const comparison = normalizeRunComparison(raw);
  if (!comparison) throw new Error("The server returned an unreadable comparison.");
  return comparison;
}
