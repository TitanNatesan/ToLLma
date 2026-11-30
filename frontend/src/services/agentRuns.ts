/**
 * Agent-runs API client (`/api/v1/agent-runs/*`).
 *
 * Session test-invoke, run/step inspector reads, SSE event stream, cancel,
 * and approval approve/reject/list. Approve resumes the run; reject parks it
 * terminal (backend `decide_or_404`). The `comment` reason is sent on every
 * decision and the backend persists it as `decision_note` (read back on the
 * list/single reads; the inbox renders the backend note whenever present).
 *
 * Authz is server-owned (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken } from "@/store/auth";
import { newIdempotencyKey } from "@/services/agents";

export const AGENT_RUNS_BASE = "/api/v1/agent-runs";

export interface AgentRunOut {
  id: string;
  agent_id: string;
  agent_version_id: string;
  owner_user_id: string | null;
  owner_org_id: string | null;
  initiated_by_user_id: string;
  api_key_id: string | null;
  conversation_id: string | null;
  trace_id: string;
  status: string;
  idempotency_key: string;
  total_tokens: number;
  total_cost_usd: number;
  latency_ms: number | null;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  cancelled_by: string | null;
  replayed: boolean;
}

export interface AgentRunStep {
  id: string;
  run_id: string;
  seq: number;
  kind: string;
  status: string;
  trace_id: string | null;
  latency_ms: number | null;
  tokens: Record<string, unknown> | null;
  cost_usd: number | null;
  error_code: string | null;
}

export interface AgentRunApproval {
  id: string;
  run_id: string;
  step_id: string | null;
  status: string;
  requested_by: string;
  decided_by: string | null;
  decision_note: string | null;
  expires_at: string | null;
}

export interface TestInvokeInput {
  agent_id: string;
  input: string;
  conversation_id?: string | null;
  idempotency_key?: string | null;
  version_no?: number | null;
}

export function isAgentRunStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

export function isAgentRunUnavailable(error: unknown): boolean {
  return isAgentRunStatus(error, 404);
}

export function testInvokeAgent(body: TestInvokeInput): Promise<AgentRunOut> {
  return apiRequest<AgentRunOut>(`${AGENT_RUNS_BASE}/test`, {
    method: "POST",
    headers: { "Idempotency-Key": body.idempotency_key ?? newIdempotencyKey() },
    body: JSON.stringify({
      agent_id: body.agent_id,
      input: body.input,
      conversation_id: body.conversation_id ?? null,
      idempotency_key: body.idempotency_key ?? null,
      version_no: body.version_no ?? null,
    }),
  });
}

export function getAgentRunOut(runId: string): Promise<AgentRunOut> {
  return apiRequest<AgentRunOut>(`${AGENT_RUNS_BASE}/${encodeURIComponent(runId)}`);
}

export function listAgentRunStepsOut(runId: string): Promise<AgentRunStep[]> {
  return apiRequest<AgentRunStep[]>(`${AGENT_RUNS_BASE}/${encodeURIComponent(runId)}/steps`);
}

export function cancelAgentRun(runId: string): Promise<AgentRunOut> {
  return apiRequest<AgentRunOut>(`${AGENT_RUNS_BASE}/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function approveRunApproval(id: string, comment?: string | null): Promise<AgentRunOut> {
  return apiRequest<AgentRunOut>(`${AGENT_RUNS_BASE}/approvals/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    body: JSON.stringify({ comment: comment ?? null }),
  });
}

export function rejectRunApproval(id: string, comment?: string | null): Promise<AgentRunOut> {
  return apiRequest<AgentRunOut>(`${AGENT_RUNS_BASE}/approvals/${encodeURIComponent(id)}/reject`, {
    method: "POST",
    body: JSON.stringify({ comment: comment ?? null }),
  });
}

/**
 * Single-approval read (`GET /api/v1/agent-runs/approvals/{approval_id}`,
 * incl. `decision_note`). Callers must still tolerate 404 (oracle-hidden).
 */
export function getRunApproval(id: string): Promise<AgentRunApproval> {
  return apiRequest<AgentRunApproval>(
    `${AGENT_RUNS_BASE}/approvals/${encodeURIComponent(id)}`,
  );
}

export function listRunApprovals(runId: string): Promise<AgentRunApproval[]> {
  return apiRequest<AgentRunApproval[]>(
    `${AGENT_RUNS_BASE}/${encodeURIComponent(runId)}/approvals`,
  );
}

export interface RunStreamEvent {
  event: string;
  data: Record<string, unknown>;
}

/**
 * SSE stream for one run (`GET /api/v1/agent-runs/{id}/events`). Resolves the
 * unsubscribe function; the AbortController stays caller-owned so a single
 * controller can cancel both the stream and the polling loop around it.
 */
export async function subscribeRunEvents(
  runId: string,
  signal: AbortSignal,
  onEvent: (event: RunStreamEvent) => void,
  opts?: { token?: string | null },
): Promise<void> {
  const headers = new Headers({ Accept: "text/event-stream" });
  const token = opts?.token ?? getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(apiUrl(`${AGENT_RUNS_BASE}/${encodeURIComponent(runId)}/events`), {
    headers,
    credentials: "include",
    signal,
  });
  if (!res.ok || !res.body) {
    const body = await res.text().catch(() => "");
    let data: unknown = body;
    try {
      data = JSON.parse(body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, res.statusText, data, `GET ${AGENT_RUNS_BASE}/${runId}/events -> ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "message";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const frames = buf.split("\n\n");
      buf = frames.pop() ?? "";
      for (const frame of frames) {
        let dataText: string | null = null;
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim() || "message";
          else if (line.startsWith("data:")) dataText = line.slice(5).trim();
        }
        if (dataText === null) continue;
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse(dataText) as Record<string, unknown>;
        } catch {
          data = { raw: dataText };
        }
        onEvent({ event, data });
        event = "message";
      }
    }
  } finally {
    reader.releaseLock();
  }
}
