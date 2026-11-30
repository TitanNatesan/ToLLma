/**
 * Agents + secrets API client (`/api/v1/agents/*`, `/api/v1/secrets/*`).
 *
 * Mirrors the backend routers exactly: field names, shapes, and lifecycle
 * (versions immutable; publish/rollback are pointer moves; archive terminal).
 * Secrets are write-only material: create/rotate send `material` once over
 * TLS and every read exposes metadata + `masked_hint` only — this client
 * never stores, logs, or renders secret material.
 *
 * Authz is server-owned (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken } from "@/store/auth";

export const AGENTS_BASE = "/api/v1/agents";
export const SECRETS_BASE = "/api/v1/secrets";

export interface Agent {
  id: string;
  name: string;
  description: string | null;
  visibility: string;
  owner_org_id: string | null;
  active_version_id: string | null;
  active_version_no: number | null;
  version_count: number | null;
  created_at: string;
  updated_at: string;
}

export interface AgentBindings {
  tool_ids: string[];
  kb_ids: string[];
  policy_ids: string[];
}

export interface AgentVersion {
  id: string;
  agent_id: string;
  version_no: number;
  instructions: string;
  model_config: Record<string, unknown>;
  memory_config: Record<string, unknown>;
  execution_limits: Record<string, unknown>;
  status: string;
  published_at: string | null;
  created_at: string;
  tool_ids: string[];
  kb_ids: string[];
  policy_ids: string[];
}

export type AgentRunStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "succeeded"
  | "failed"
  | string;

export interface AgentRun {
  id: string;
  agent_id: string;
  agent_version_id: string;
  owner_org_id: string | null;
  initiated_by_user_id: string;
  api_key_id: string | null;
  conversation_id: string | null;
  trace_id: string;
  status: AgentRunStatus;
  total_tokens: number;
  total_cost_usd: number;
  latency_ms: number | null;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  created_at: string;
}

export interface AgentStep {
  id: string;
  run_id: string;
  seq: number;
  kind: string;
  status: string;
  prompt_log_id: string | null;
  trace_id: string | null;
  latency_ms: number | null;
  tokens: Record<string, unknown> | null;
  cost_usd: number | null;
  error_code: string | null;
  created_at: string;
}

export interface AgentGrant {
  id: string;
  agent_id: string;
  grantee_user_id: string | null;
  grantee_team_id: string | null;
  role: string;
  created_at: string;
}

/** Secret metadata only. There is deliberately no `material` field here. */
export interface SecretMeta {
  id: string;
  name: string;
  kind: string;
  current_version_no: number;
  expires_at: string | null;
  rotated_at: string | null;
  masked_hint: string;
  owner_org_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SecretAccessEvent {
  id: string;
  secret_id: string;
  actor_user_id: string | null;
  purpose: Record<string, unknown>;
  created_at: string;
}

export interface AgentPage {
  items: Agent[];
  /** Opaque cursor for the next page; null when the backend has no more. */
  nextCursor: string | null;
}

export interface AgentVersionPage {
  items: AgentVersion[];
  nextCursor: string | null;
}

export interface AgentRunPage {
  items: AgentRun[];
  nextCursor: string | null;
}

export interface AgentStepPage {
  items: AgentStep[];
  nextCursor: string | null;
}

export interface SecretPage {
  items: SecretMeta[];
  nextCursor: string | null;
}

export interface SecretAccessEventPage {
  items: SecretAccessEvent[];
  nextCursor: string | null;
}

export interface AgentCreateInput {
  name: string;
  description?: string | null;
  visibility?: "private" | "org";
  owner_org_id?: string | null;
}

export interface AgentUpdateInput {
  name?: string;
  description?: string | null;
  visibility?: "private" | "org";
}

export interface AgentVersionCreateInput {
  instructions: string;
  model_config: Record<string, unknown>;
  memory_config?: Record<string, unknown>;
  execution_limits: Record<string, unknown>;
  bindings?: { tool_ids?: string[]; kb_ids?: string[]; policy_ids?: string[] } | null;
}

export interface AgentGrantCreateInput {
  grantee_user_id?: string | null;
  grantee_team_id?: string | null;
  role: "viewer" | "editor" | "runner";
}

export interface SecretCreateInput {
  name: string;
  kind: "provider" | "tool" | "mcp" | "integration";
  /** Write-only: sent once, never read back. Callers must drop it after send. */
  material: string;
  expires_at?: string | null;
  owner_org_id?: string | null;
}

export function isAgentStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no agents routes yet (or the row is oracle-hidden). */
export function isAgentUnavailable(error: unknown): boolean {
  return isAgentStatus(error, 404);
}

/** Runs that still need polling: queued/running only. awaiting_approval
 *  waits on a human (inbox), terminal states never change. */
export function shouldPollRun(status: string | null | undefined): boolean {
  return status === "queued" || status === "running";
}

/** Fresh idempotency key for test-invoke sends. */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function pageQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === null || v === undefined || v === "") continue;
    q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/**
 * Paged read with explicit token injection. Callers pass primitives (ids,
 * paging); the token defaults to the auth-store getter so background reads
 * stay one-liners while tests can inject `token: null` explicitly.
 */
async function listPaged<T>(
  path: string,
  opts?: { token?: string | null; signal?: AbortSignal },
): Promise<{ items: T[]; nextCursor: string | null }> {
  const headers = new Headers();
  const token = opts?.token ?? getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(apiUrl(path), {
    cache: "no-store",
    credentials: "include",
    headers,
    signal: opts?.signal,
  });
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
  const items = Array.isArray(payload) ? (payload as T[]) : [];
  return { items, nextCursor: res.headers.get("X-Next-Cursor") };
}

// --- agents ---------------------------------------------------------------

/** Token/signal injection for paged reads. Omitted → auth-store fallback. */
export interface ListOpts {
  token?: string | null;
  signal?: AbortSignal;
}

export interface AgentListParams {
  owner_org_id?: string | null;
  limit?: number;
  cursor?: string;
}

export function listAgents(params: AgentListParams & ListOpts = {}): Promise<AgentPage> {
  return listPaged<Agent>(
    `${AGENTS_BASE}${pageQuery({
      owner_org_id: params.owner_org_id ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
    params,
  );
}

export function getAgent(id: string): Promise<Agent> {
  return apiRequest<Agent>(`${AGENTS_BASE}/${encodeURIComponent(id)}`);
}

export function createAgent(body: AgentCreateInput): Promise<Agent> {
  return apiRequest<Agent>(AGENTS_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function updateAgent(id: string, body: AgentUpdateInput): Promise<Agent> {
  return apiRequest<Agent>(`${AGENTS_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteAgent(id: string): Promise<void> {
  return apiRequest<void>(`${AGENTS_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

// --- versions (immutable rows; publish/rollback move the pointer) ----------

export function listAgentVersions(id: string, opts?: { limit?: number; cursor?: string } & ListOpts): Promise<AgentVersionPage> {
  return listPaged<AgentVersion>(
    `${AGENTS_BASE}/${encodeURIComponent(id)}/versions${pageQuery({
      limit: opts?.limit ?? 50,
      cursor: opts?.cursor ?? undefined,
    })}`,
    opts,
  );
}

export function getAgentVersion(id: string, versionNo: number): Promise<AgentVersion> {
  return apiRequest<AgentVersion>(
    `${AGENTS_BASE}/${encodeURIComponent(id)}/versions/${versionNo}`,
  );
}

export function createAgentVersion(id: string, body: AgentVersionCreateInput): Promise<AgentVersion> {
  return apiRequest<AgentVersion>(`${AGENTS_BASE}/${encodeURIComponent(id)}/versions`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function publishAgentVersion(id: string, version_no: number): Promise<Agent> {
  return apiRequest<Agent>(`${AGENTS_BASE}/${encodeURIComponent(id)}/publish`, {
    method: "POST",
    body: JSON.stringify({ version_no }),
  });
}

export function rollbackAgentVersion(id: string, version_no: number): Promise<Agent> {
  return apiRequest<Agent>(`${AGENTS_BASE}/${encodeURIComponent(id)}/rollback`, {
    method: "POST",
    body: JSON.stringify({ version_no }),
  });
}

export function archiveAgentVersion(id: string, version_no: number): Promise<AgentVersion> {
  return apiRequest<AgentVersion>(`${AGENTS_BASE}/${encodeURIComponent(id)}/archive`, {
    method: "POST",
    body: JSON.stringify({ version_no }),
  });
}

// --- grants ---------------------------------------------------------------

export function listAgentGrants(id: string): Promise<AgentGrant[]> {
  return apiRequest<AgentGrant[]>(`${AGENTS_BASE}/${encodeURIComponent(id)}/grants`);
}

export function createAgentGrant(id: string, body: AgentGrantCreateInput): Promise<AgentGrant> {
  return apiRequest<AgentGrant>(`${AGENTS_BASE}/${encodeURIComponent(id)}/grants`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function deleteAgentGrant(id: string, grantId: string): Promise<void> {
  return apiRequest<void>(
    `${AGENTS_BASE}/${encodeURIComponent(id)}/grants/${encodeURIComponent(grantId)}`,
    { method: "DELETE" },
  );
}

// --- runs / steps (inspector reads on the agents router) -------------------

export function listAgentRuns(
  id: string,
  opts?: { status?: string; limit?: number; cursor?: string } & ListOpts,
): Promise<AgentRunPage> {
  return listPaged<AgentRun>(
    `${AGENTS_BASE}/${encodeURIComponent(id)}/runs${pageQuery({
      status: opts?.status ?? undefined,
      limit: opts?.limit ?? 50,
      cursor: opts?.cursor ?? undefined,
    })}`,
    opts,
  );
}

export function getAgentRun(runId: string): Promise<AgentRun> {
  return apiRequest<AgentRun>(`${AGENTS_BASE}/runs/${encodeURIComponent(runId)}`);
}

export function listAgentRunSteps(
  runId: string,
  opts?: { limit?: number; cursor?: string },
): Promise<AgentStepPage> {
  return listPaged<AgentStep>(
    `${AGENTS_BASE}/runs/${encodeURIComponent(runId)}/steps${pageQuery({
      limit: opts?.limit ?? 50,
      cursor: opts?.cursor ?? undefined,
    })}`,
  );
}

// --- secrets (metadata + masked_hint only) ---------------------------------

export function listSecrets(params: { owner_org_id?: string | null; limit?: number; cursor?: string } & ListOpts = {}): Promise<SecretPage> {
  return listPaged<SecretMeta>(
    `${SECRETS_BASE}${pageQuery({
      owner_org_id: params.owner_org_id ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
    params,
  );
}

export function getSecret(id: string): Promise<SecretMeta> {
  return apiRequest<SecretMeta>(`${SECRETS_BASE}/${encodeURIComponent(id)}`);
}

export function createSecret(body: SecretCreateInput): Promise<SecretMeta> {
  return apiRequest<SecretMeta>(SECRETS_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function patchSecret(id: string, body: { name?: string; expires_at?: string | null }): Promise<SecretMeta> {
  return apiRequest<SecretMeta>(`${SECRETS_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteSecret(id: string): Promise<void> {
  return apiRequest<void>(`${SECRETS_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Write-only material in, metadata out. The response never carries material. */
export function rotateSecret(id: string, material: string): Promise<SecretMeta> {
  return apiRequest<SecretMeta>(`${SECRETS_BASE}/${encodeURIComponent(id)}/rotate`, {
    method: "POST",
    body: JSON.stringify({ material }),
  });
}

export function listSecretAccessEvents(
  id: string,
  opts?: { limit?: number; cursor?: string },
): Promise<SecretAccessEventPage> {
  return listPaged<SecretAccessEvent>(
    `${SECRETS_BASE}/${encodeURIComponent(id)}/access-events${pageQuery({
      limit: opts?.limit ?? 50,
      cursor: opts?.cursor ?? undefined,
    })}`,
  );
}
