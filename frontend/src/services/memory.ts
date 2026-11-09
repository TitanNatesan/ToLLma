/**
 * Memory API client (`/api/v1/memory/*`).
 *
 * Mirrors TOLLMA_V2_API_CONTRACTS.md §8 exactly: field names, shapes, and
 * lifecycle (facts are immutable rows — correct mints a NEW fact with
 * `supersedes_id`; delete is a tombstone row + Qdrant point removal, never a
 * hard delete). Content is Fernet-encrypted server-side and decrypted for
 * the owner only — this client never caches or logs fact bodies.
 *
 * Authz is server-owned (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken, useAuthStore } from "@/store/auth";

export const MEMORY_BASE = "/api/v1/memory";

/** Backend-validated fact scopes (memory_facts.scope_type). */
export const MEMORY_SCOPES = ["user", "org", "agent"] as const;
export type MemoryScopeType = (typeof MEMORY_SCOPES)[number];

/** Backend-validated fact statuses. */
export const MEMORY_STATUSES = ["active", "corrected", "deleted"] as const;
export type MemoryStatus = (typeof MEMORY_STATUSES)[number] | string;

export interface MemoryFact {
  id: string;
  scope_type: string;
  scope_id: string;
  /** Decrypted body (owner only). Never logged; rendered only in the UI. */
  content: string | null;
  importance: number | null;
  expires_at: string | null;
  status: string;
  supersedes_id: string | null;
  agent_id: string | null;
  provenance: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface MemoryCreateInput {
  scope_type: MemoryScopeType | string;
  scope_id: string;
  content: string;
  importance?: number | null;
  expires_at?: string | null;
  provenance?: Record<string, unknown> | null;
  agent_id?: string | null;
  /** Backend 422s when sensitive without consent. */
  sensitive?: boolean;
  consent?: boolean;
}

export interface MemoryListParams {
  scope_type: string;
  scope_id: string;
  limit?: number;
  cursor?: string;
  status?: string;
}

export interface MemoryPage {
  items: MemoryFact[];
  /** Opaque cursor for the next page; null when the backend has no more. */
  nextCursor: string | null;
}

export interface RecallHit {
  fact_id: string;
  score: number;
  content: string | null;
  importance: number | null;
}

export interface RecallPreviewInput {
  scope_type: string;
  scope_id: string;
  query: string;
  top_k?: number;
  /** Sensitive facts stay hidden unless both are true (backend default). */
  include_sensitive?: boolean;
  consent?: boolean;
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

/** Normalize one fact row; unknown shapes yield no fact (null). Never throws. */
export function normalizeFact(raw: unknown): MemoryFact | null {
  const r = asRecord(raw);
  const id = asString(r.id);
  if (!id) return null;
  const prov = r.provenance;
  return {
    id,
    scope_type: asString(r.scope_type) ?? "",
    scope_id: asString(r.scope_id) ?? "",
    content: asString(r.content),
    importance: asNumber(r.importance),
    expires_at: asString(r.expires_at),
    status: asString(r.status) ?? "unknown",
    supersedes_id: asString(r.supersedes_id),
    agent_id: asString(r.agent_id),
    provenance:
      prov !== null && typeof prov === "object" && !Array.isArray(prov)
        ? (prov as Record<string, unknown>)
        : null,
    created_at: asString(r.created_at) ?? "",
    updated_at: asString(r.updated_at) ?? "",
  };
}

function asHit(v: unknown): RecallHit | null {
  const r = asRecord(v);
  const factId = asString(r.fact_id) ?? asString(r.id);
  if (!factId) return null;
  return {
    fact_id: factId,
    score: asNumber(r.score) ?? 0,
    content: asString(r.content),
    importance: asNumber(r.importance),
  };
}

/** Normalize the recall-preview payload (`{hits: [...]}` or bare array). Never throws. */
export function normalizeRecallHits(raw: unknown): RecallHit[] {
  const items = Array.isArray(raw) ? raw : asRecord(raw).hits;
  if (!Array.isArray(items)) return [];
  return items.map(asHit).filter((h): h is RecallHit => h !== null);
}

export function isMemoryStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no memory routes yet (or the row is oracle-hidden). */
export function isMemoryUnavailable(error: unknown): boolean {
  return isMemoryStatus(error, 404);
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
 * Scope-filtered fact list. The next-page cursor travels the `X-Next-Cursor`
 * response header (falling back to a body cursor field), so this stays a raw
 * fetch: apiRequest only returns the parsed body. Accepts both the `{items}`
 * envelope and bare-array bodies.
 */
export async function listMemoryFacts(params: MemoryListParams): Promise<MemoryPage> {
  const headers = new Headers();
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(
    apiUrl(
      `${MEMORY_BASE}${pageQuery({
        scope_type: params.scope_type,
        scope_id: params.scope_id,
        limit: params.limit ?? 50,
        cursor: params.cursor,
        status: params.status,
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
    throw new ApiError(res.status, res.statusText, data, `GET ${MEMORY_BASE} -> ${res.status}`);
  }
  const payload: unknown = await res.json().catch(() => []);
  const envelope = asRecord(payload);
  const raw = Array.isArray(payload) ? payload : Array.isArray(envelope.items) ? envelope.items : [];
  const items = (raw as unknown[]).map(normalizeFact).filter((f): f is MemoryFact => f !== null);
  const bodyCursor = Array.isArray(payload)
    ? null
    : (asString(envelope.nextCursor) ?? asString(envelope.next_cursor));
  return { items, nextCursor: res.headers.get("X-Next-Cursor") || bodyCursor || null };
}

export async function createMemoryFact(body: MemoryCreateInput): Promise<MemoryFact> {
  const raw = await apiRequest<unknown>(MEMORY_BASE, { method: "POST", body: JSON.stringify(body) });
  const fact = normalizeFact(raw);
  if (!fact) throw new Error("The server returned an unreadable fact.");
  return fact;
}

/** Correction mints a NEW fact row (old → `corrected`); never an UPDATE. */
export async function correctMemoryFact(id: string, content: string): Promise<MemoryFact> {
  const raw = await apiRequest<unknown>(`${MEMORY_BASE}/${encodeURIComponent(id)}/correct`, {
    method: "POST",
    body: JSON.stringify({ content }),
  });
  const fact = normalizeFact(raw);
  if (!fact) throw new Error("The server returned an unreadable fact.");
  return fact;
}

/** Tombstone delete (row kept, Qdrant point removed). */
export function deleteMemoryFact(id: string): Promise<void> {
  return apiRequest<void>(`${MEMORY_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Read-only recall preview for the agent builder (same tenant-first filter as runtime). */
export async function recallPreview(body: RecallPreviewInput): Promise<RecallHit[]> {
  const raw = await apiRequest<unknown>(`${MEMORY_BASE}/recall-preview`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  return normalizeRecallHits(raw);
}
