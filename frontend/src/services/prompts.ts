/**
 * Prompts API client (`/api/v1/prompts/*`).
 *
 * Mirrors TOLLMA_V2_API_CONTRACTS.md §3 exactly: field names, shapes, and
 * lifecycle (draft versions → publish pointer-move → archive terminal).
 * Versions are immutable and never edited or deleted; rollback is a publish
 * of an older row.
 *
 * PROPOSED backend (V2 Phase 3): these routes 404 until the backend lands.
 * Every getter treats 404 as "not available yet" so pages degrade to honest
 * empty/error states instead of crashing. Authz is server-owned
 * (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken } from "@/store/auth";

export const PROMPTS_BASE = "/api/v1/prompts";

export interface PromptTemplate {
  id: string;
  name: string;
  description: string | null;
  variable_schema: Record<string, unknown> | null;
  owner_org_id: string | null;
  is_archived: boolean;
  current_version_id: string | null;
  /** Denormalized pointer for list rendering; absent on older responses. */
  current_version_no?: number | null;
  version_count?: number | null;
  created_at: string;
  updated_at: string;
}

export interface PromptVersion {
  id: string;
  template_id: string;
  version_no: number;
  system_text: string | null;
  user_template: string;
  params: Record<string, unknown> | null;
  slot: string | null;
  agent_version_id: string | null;
  sha256: string;
  status: string;
  published_at: string | null;
  created_at: string;
}

export interface PromptRenderResult {
  system_text: string;
  user_text: string;
  missing: string[];
}

export interface PromptTestTokens {
  in: number;
  out: number;
}

export interface PromptTestResult {
  output: string;
  tokens: PromptTestTokens;
  cost_usd: number;
  prompt_log_id: string | null;
  trace_id: string | null;
}

export interface PromptCompareResult {
  a: PromptTestResult;
  b: PromptTestResult;
}

export interface PromptPage {
  items: PromptTemplate[];
  /** Opaque cursor for the next page; null when the backend has no more. */
  nextCursor: string | null;
}

export interface VersionPage {
  items: PromptVersion[];
  nextCursor: string | null;
}

export interface PromptCreateInput {
  name: string;
  description?: string | null;
  variable_schema?: Record<string, unknown> | null;
  owner_org_id?: string | null;
}

export interface PromptUpdateInput {
  description?: string | null;
  is_archived?: boolean;
}

export interface PromptVersionCreateInput {
  system_text?: string | null;
  user_template: string;
  params?: Record<string, unknown> | null;
  slot?: string | null;
  agent_version_id?: string | null;
}

/** `{{name}}` placeholders across template texts, unique and order-stable. */
export function extractVariables(...templates: Array<string | null | undefined>): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const text of templates) {
    if (!text) continue;
    for (const match of text.matchAll(/\{\{\s*([A-Za-z0-9_.]+)\s*\}\}/g)) {
      const name = match[1];
      if (!seen.has(name)) {
        seen.add(name);
        out.push(name);
      }
    }
  }
  return out;
}

/** Placeholders with no non-empty value assigned. */
export function findMissingVariables(names: string[], values: Record<string, string>): string[] {
  return names.filter((n) => (values[n] ?? "").trim() === "");
}

/** Filter variable_schema (when present) down to required entries only. */
export function requiredSchemaVars(schema: Record<string, unknown> | null | undefined): string[] {
  if (!schema || typeof schema !== "object") return [];
  const required = (schema as { required?: unknown }).required;
  if (!Array.isArray(required)) return [];
  return required.filter((v): v is string => typeof v === "string");
}

export function isPromptStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no prompts routes yet (or the row is oracle-hidden). */
export function isPromptUnavailable(error: unknown): boolean {
  return isPromptStatus(error, 404);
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

export interface PromptListParams {
  owner_org_id?: string | null;
  archived?: boolean;
  limit?: number;
  cursor?: string;
}

export function listPrompts(params: PromptListParams = {}): Promise<PromptPage> {
  return listPaged<PromptTemplate>(
    `${PROMPTS_BASE}${pageQuery({
      owner_org_id: params.owner_org_id ?? undefined,
      archived: params.archived ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
  ).then(({ items, nextCursor }) => ({ items, nextCursor }));
}

export function getPrompt(id: string): Promise<PromptTemplate> {
  return apiRequest<PromptTemplate>(`${PROMPTS_BASE}/${encodeURIComponent(id)}`);
}

export function createPrompt(body: PromptCreateInput): Promise<PromptTemplate> {
  return apiRequest<PromptTemplate>(PROMPTS_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function updatePrompt(id: string, body: PromptUpdateInput): Promise<PromptTemplate> {
  return apiRequest<PromptTemplate>(`${PROMPTS_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deletePrompt(id: string): Promise<void> {
  return apiRequest<void>(`${PROMPTS_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function listPromptVersions(id: string, opts?: { limit?: number; cursor?: string }): Promise<VersionPage> {
  return listPaged<PromptVersion>(
    `${PROMPTS_BASE}/${encodeURIComponent(id)}/versions${pageQuery({
      limit: opts?.limit ?? 50,
      cursor: opts?.cursor ?? undefined,
    })}`,
  ).then(({ items, nextCursor }) => ({ items, nextCursor }));
}

export function createPromptVersion(id: string, body: PromptVersionCreateInput): Promise<PromptVersion> {
  return apiRequest<PromptVersion>(`${PROMPTS_BASE}/${encodeURIComponent(id)}/versions`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function publishPromptVersion(id: string, version_no: number): Promise<PromptTemplate> {
  return apiRequest<PromptTemplate>(`${PROMPTS_BASE}/${encodeURIComponent(id)}/publish`, {
    method: "POST",
    body: JSON.stringify({ version_no }),
  });
}

export function renderPrompt(
  id: string,
  body: { version_no?: number; variables: Record<string, string> },
): Promise<PromptRenderResult> {
  return apiRequest<PromptRenderResult>(`${PROMPTS_BASE}/${encodeURIComponent(id)}/render`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function testPrompt(
  id: string,
  body: { version_no?: number; variables?: Record<string, string>; model_id?: string },
): Promise<PromptTestResult> {
  return apiRequest<PromptTestResult>(`${PROMPTS_BASE}/${encodeURIComponent(id)}/test`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function comparePromptVersions(
  id: string,
  body: { a_version_no: number; b_version_no: number; variables?: Record<string, string>; model_id?: string },
): Promise<PromptCompareResult> {
  return apiRequest<PromptCompareResult>(`${PROMPTS_BASE}/${encodeURIComponent(id)}/compare`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}
