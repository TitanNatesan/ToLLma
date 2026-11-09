/**
 * Tools + MCP servers API client (`/api/v1/tools/*`, `/api/v1/mcp-servers/*`).
 *
 * Registry CRUD, credential binding (secret id only — material never crosses
 * this client), test-invoke, tool-approval decisions, MCP server CRUD, and
 * MCP discovery. Authz is server-owned (404-oracle); never gate on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken } from "@/store/auth";

export const TOOLS_BASE = "/api/v1/tools";
export const MCP_BASE = "/api/v1/mcp-servers";

export interface Tool {
  id: string;
  name: string;
  kind: string;
  schema: Record<string, unknown>;
  timeout_s: number;
  max_concurrency: number;
  risk: string;
  approval_required: boolean;
  has_credential: boolean;
  mcp_server_id: string | null;
  owner_org_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ToolCreateInput {
  name: string;
  kind: "http" | "mcp";
  schema?: Record<string, unknown>;
  timeout_s?: number;
  max_concurrency?: number;
  risk?: "low" | "high";
  approval_required?: boolean;
  mcp_server_id?: string | null;
  owner_org_id?: string | null;
}

export interface ToolUpdateInput {
  name?: string;
  timeout_s?: number;
  max_concurrency?: number;
  risk?: "low" | "high";
  approval_required?: boolean;
}

export interface ToolInvocation {
  tool_id: string;
  status: string;
  output: string | null;
  approval_id: string | null;
  latency_ms: number | null;
  error_code: string | null;
}

export interface McpServer {
  id: string;
  name: string;
  base_url: string;
  transport: string;
  has_secret: boolean;
  timeout_s: number;
  owner_org_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface McpServerCreateInput {
  name: string;
  base_url: string;
  transport: "sse" | "streamable-http";
  secret_id?: string | null;
  timeout_s?: number;
  owner_org_id?: string | null;
}

export interface DiscoveredTool {
  tool_id: string;
  name: string;
  kind: string;
}

export interface ToolPage {
  items: Tool[];
  nextCursor: string | null;
}

export interface McpPage {
  items: McpServer[];
  nextCursor: string | null;
}

export function isToolStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

export function isToolUnavailable(error: unknown): boolean {
  return isToolStatus(error, 404);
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

async function listPaged<T>(path: string): Promise<{ items: T[]; nextCursor: string | null }> {
  const headers = new Headers();
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(apiUrl(path), { cache: "no-store", credentials: "include", headers });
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

// --- tools ---------------------------------------------------------------

export function listTools(params: { owner_org_id?: string | null; limit?: number; cursor?: string } = {}): Promise<ToolPage> {
  return listPaged<Tool>(
    `${TOOLS_BASE}${pageQuery({
      owner_org_id: params.owner_org_id ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
  );
}

export function getTool(id: string): Promise<Tool> {
  return apiRequest<Tool>(`${TOOLS_BASE}/${encodeURIComponent(id)}`);
}

export function createTool(body: ToolCreateInput): Promise<Tool> {
  return apiRequest<Tool>(TOOLS_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function patchTool(id: string, body: ToolUpdateInput): Promise<Tool> {
  return apiRequest<Tool>(`${TOOLS_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteTool(id: string): Promise<void> {
  return apiRequest<void>(`${TOOLS_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Binds an existing secret by id. Material is never sent here. */
export function bindToolCredential(id: string, secret_id: string): Promise<Tool> {
  return apiRequest<Tool>(`${TOOLS_BASE}/${encodeURIComponent(id)}/credential`, {
    method: "POST",
    body: JSON.stringify({ secret_id }),
  });
}

export function testInvokeTool(id: string, body: { args?: Record<string, unknown>; endpoint?: string | null }): Promise<ToolInvocation> {
  return apiRequest<ToolInvocation>(`${TOOLS_BASE}/${encodeURIComponent(id)}/test-invoke`, {
    method: "POST",
    body: JSON.stringify({ args: body.args ?? {}, endpoint: body.endpoint ?? null }),
  });
}

export function approveToolApproval(id: string, comment?: string | null): Promise<unknown> {
  return apiRequest<unknown>(`${TOOLS_BASE}/approvals/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    body: JSON.stringify({ comment: comment ?? null }),
  });
}

export function rejectToolApproval(id: string, comment?: string | null): Promise<unknown> {
  return apiRequest<unknown>(`${TOOLS_BASE}/approvals/${encodeURIComponent(id)}/reject`, {
    method: "POST",
    body: JSON.stringify({ comment: comment ?? null }),
  });
}

// --- mcp servers -----------------------------------------------------------

export function listMcpServers(params: { owner_org_id?: string | null; limit?: number; cursor?: string } = {}): Promise<McpPage> {
  return listPaged<McpServer>(
    `${MCP_BASE}${pageQuery({
      owner_org_id: params.owner_org_id ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
  );
}

export function getMcpServer(id: string): Promise<McpServer> {
  return apiRequest<McpServer>(`${MCP_BASE}/${encodeURIComponent(id)}`);
}

export function createMcpServer(body: McpServerCreateInput): Promise<McpServer> {
  return apiRequest<McpServer>(MCP_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function patchMcpServer(id: string, body: { name?: string; base_url?: string; timeout_s?: number }): Promise<McpServer> {
  return apiRequest<McpServer>(`${MCP_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteMcpServer(id: string): Promise<void> {
  return apiRequest<void>(`${MCP_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function discoverMcpServer(id: string): Promise<DiscoveredTool[]> {
  return apiRequest<DiscoveredTool[]>(`${MCP_BASE}/${encodeURIComponent(id)}/discover`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}
