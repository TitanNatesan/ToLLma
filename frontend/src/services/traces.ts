/**
 * Traces explorer client (`/api/v1/traces/*`, read-only).
 *
 * Mirrors TOLLMA_V2_API_CONTRACTS.md §9 exactly: list + detail reads only —
 * no user DELETE (retention purge by `started_at`; erasure flows through the
 * privacy API). The detail carries `trace + spans[]` (tree via
 * `parent_span_id`).
 *
 * REFS ONLY: spans carry usage/cost/latency plus pointer refs
 * (`trace_id`, `prompt_log_id`, `session_key`) — never message bodies.
 * Bodies live in EXISTS PromptLog; this client must never render content.
 *
 * Authz is server-owned (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken, useAuthStore } from "@/store/auth";

export const TRACES_BASE = "/api/v1/traces";

/**
 * Backend-validated trace scopes. The traces `_scope` gate allows only
 * user|org (agent → 422).
 * NOTE: agent-scoped traces are future work — re-add "agent" here once the
 * backend grows an agent trace leg.
 */
export const TRACE_SCOPES = ["user", "org"] as const;
export type TraceScopeType = (typeof TRACE_SCOPES)[number];

export interface TraceSummary {
  trace_id: string;
  scope_type: string;
  scope_id: string;
  root_kind: string;
  status: string;
  started_at: string;
  finished_at: string | null;
}

export interface TraceSpan {
  span_id: string;
  trace_id: string;
  parent_span_id: string | null;
  name: string;
  kind: string;
  status: string;
  latency_ms: number | null;
  total_tokens: number | null;
  total_cost: string | number | null;
  /** Pointer refs only — never bodies. */
  prompt_log_id: string | null;
  session_key: string | null;
  error_code: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface TraceDetail {
  trace: TraceSummary;
  spans: TraceSpan[];
  span_count: number | null;
}

export interface TraceListParams {
  scope_type: string;
  scope_id?: string;
  status?: string;
  limit?: number;
}

/** Scope gate for the detail read (trace detail requires `scope_type`). */
export interface TraceScope {
  scope_type: string;
  scope_id?: string | null;
}

export interface TracePage {
  items: TraceSummary[];
  /** Opaque cursor for the next page; null when the backend has no more. */
  nextCursor: string | null;
}

/** One tree node for the span explorer (depth computed at build time). */
export interface SpanNode {
  span: TraceSpan;
  depth: number;
  children: SpanNode[];
}

function asString(v: unknown): string | null {
  return typeof v === "string" ? v : null;
}

function asNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function asDecimal(v: unknown): string | number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") return v.trim();
  return null;
}

function asRecord(v: unknown): Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};
}

/** Normalize one trace row (live TraceRead: refs + root kind, no bodies). Never throws. */
export function normalizeTrace(raw: unknown): TraceSummary | null {
  const r = asRecord(raw);
  const traceId = asString(r.trace_id) ?? asString(r.id);
  if (!traceId) return null;
  return {
    trace_id: traceId,
    scope_type: asString(r.scope_type) ?? "",
    scope_id: asString(r.scope_id) ?? "",
    root_kind: asString(r.root_kind) ?? "",
    status: asString(r.status) ?? "unknown",
    started_at: asString(r.started_at) ?? asString(r.created_at) ?? "",
    finished_at: asString(r.finished_at),
  };
}

/** Normalize one free-form span row (refs only — drops any body-shaped field). Never throws. */
export function normalizeSpan(raw: unknown, traceId = ""): TraceSpan | null {
  const r = asRecord(raw);
  const spanId = asString(r.span_id) ?? asString(r.id);
  if (!spanId) return null;
  const tokens =
    asNumber(asRecord(r.tokens).total) ??
    asNumber(asRecord(r.usage).total_tokens) ??
    asNumber(r.total_tokens) ??
    asNumber(r.tokens);
  const cost = r.total_cost ?? r.cost_usd ?? r.cost ?? asRecord(r.usage).cost;
  return {
    span_id: spanId,
    trace_id: asString(r.trace_id) ?? traceId,
    parent_span_id: asString(r.parent_span_id),
    name: asString(r.name) ?? asString(r.operation) ?? spanId,
    kind: asString(r.kind) ?? "",
    status: asString(r.status) ?? "unknown",
    latency_ms: asNumber(r.latency_ms) ?? asNumber(r.duration_ms),
    total_tokens: tokens,
    total_cost: asDecimal(cost),
    prompt_log_id: asString(r.prompt_log_id),
    session_key: asString(r.session_key),
    error_code: asString(r.error_code),
    started_at: asString(r.started_at) ?? asString(r.created_at) ?? "",
    finished_at: asString(r.finished_at),
  };
}

/**
 * Flatten a live SpanNode tree (`{span, children}[]`) into rows with parent
 * links; also accepts an already-flat span array. Never throws.
 */
export function flattenSpanNodes(raw: unknown, traceId = ""): TraceSpan[] {
  const out: TraceSpan[] = [];
  const walk = (nodes: unknown, parentId: string | null) => {
    if (!Array.isArray(nodes)) return;
    for (const node of nodes) {
      const rec = asRecord(node);
      // Flat span rows carry no `span` envelope — parent stays as passed.
      const inner = "span" in rec ? rec.span : node;
      const span = normalizeSpan(inner, traceId);
      if (!span) continue;
      if (span.parent_span_id === null) span.parent_span_id = parentId;
      out.push(span);
      if ("span" in rec) walk(rec.children, span.span_id);
    }
  };
  walk(raw, null);
  return out;
}

/** Normalize the detail payload (live TraceDetail: `{trace, spans: SpanNode[], span_count}`). Never throws. */
export function normalizeTraceDetail(raw: unknown): TraceDetail | null {
  const r = asRecord(raw);
  const traceRaw = r.trace ?? raw;
  const trace = normalizeTrace(traceRaw);
  if (!trace) return null;
  const spans = flattenSpanNodes(r.spans ?? [], trace.trace_id);
  return { trace, spans, span_count: asNumber(r.span_count) };
}

/**
 * Build the span tree via `parent_span_id`. Orphans (missing parent) and
 * self cycles become roots so no span is ever dropped. Children sort by
 * `started_at`; never throws.
 */
export function buildSpanTree(spans: TraceSpan[]): SpanNode[] {
  const byId = new Map<string, SpanNode>();
  for (const span of spans) byId.set(span.span_id, { span, depth: 0, children: [] });
  const roots: SpanNode[] = [];
  for (const node of byId.values()) {
    const parentId = node.span.parent_span_id;
    const parent = parentId && parentId !== node.span.span_id ? byId.get(parentId) : undefined;
    if (parent) {
      node.depth = parent.depth + 1;
      parent.children.push(node);
    } else {
      roots.push(node);
    }
  }
  // Depth is assignment-order dependent when children precede parents; fix
  // with a single pass from the roots.
  const fix = (nodes: SpanNode[], depth: number) => {
    for (const n of nodes) {
      n.depth = depth;
      n.children.sort((a, b) => a.span.started_at.localeCompare(b.span.started_at));
      fix(n.children, depth + 1);
    }
  };
  roots.sort((a, b) => a.span.started_at.localeCompare(b.span.started_at));
  fix(roots, 0);
  return roots;
}

export function isTraceStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no trace routes yet (or the row is oracle-hidden). */
export function isTraceUnavailable(error: unknown): boolean {
  return isTraceStatus(error, 404);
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
 * Scope-filtered trace list (live TraceList `{items}`; `scope_id` optional).
 * Raw fetch like the sibling ledger clients for auth-parity.
 */
export async function listTraces(params: TraceListParams): Promise<TracePage> {
  const headers = new Headers();
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(
    apiUrl(
      `${TRACES_BASE}${pageQuery({
        scope_type: params.scope_type,
        scope_id: params.scope_id ?? undefined,
        status: params.status,
        limit: params.limit ?? 50,
      })}`,
    ),
    { cache: "no-store", credentials: "include", headers },
  );
  if (res.status === 401) useAuthStore.getState().reset();
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    let data: unknown = body;
    try {
      data = JSON.parse(body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, res.statusText, data, `GET ${TRACES_BASE} -> ${res.status}`);
  }
  const payload: unknown = await res.json().catch(() => []);
  const envelope = asRecord(payload);
  const raw = Array.isArray(payload) ? payload : Array.isArray(envelope.items) ? envelope.items : [];
  const items = (raw as unknown[]).map(normalizeTrace).filter((t): t is TraceSummary => t !== null);
  return { items, nextCursor: res.headers.get("X-Next-Cursor") };
}

/** Trace + span tree (refs only, never bodies). The detail read requires `scope_type`. */
export async function getTrace(traceId: string, scope: TraceScope): Promise<TraceDetail> {
  const raw = await apiRequest<unknown>(
    `${TRACES_BASE}/${encodeURIComponent(traceId)}${pageQuery({
      scope_type: scope.scope_type,
      scope_id: scope.scope_id ?? undefined,
    })}`,
  );
  const detail = normalizeTraceDetail(raw);
  if (!detail) throw new Error("The server returned an unreadable trace.");
  return detail;
}
