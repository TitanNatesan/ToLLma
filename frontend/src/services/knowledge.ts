/**
 * Knowledge-base API client (`/api/v1/kb/*`).
 *
 * Mirrors TOLLMA_V2_API_CONTRACTS.md §4 exactly: field names, shapes, and
 * lifecycle (documents versioned, reindex spawns a new ingest job, migration
 * cutover/rollback are pointer moves, retire is terminal for the old
 * collection).
 *
 * Backend shapes mirrored from backend/src/tollms/api/kb/schemas.py +
 * models/kb.py: field names, lifecycle (documents versioned, reindex spawns
 * a new ingest job, migration cutover/rollback are pointer moves, retire is
 * terminal for the old collection).
 * Every getter treats 404 as "not available yet" so pages degrade to honest
 * empty/error states instead of crashing. Authz is server-owned
 * (404-oracle); this client never gates on roles.
 */

import { ApiError, apiRequest, apiUrl } from "@/services/api";
import { getAccessToken } from "@/store/auth";

export const KB_BASE = "/api/v1/kb";

export interface KnowledgeBase {
  id: string;
  name: string;
  /** Required read pin (backend KBRead: non-nullable UUID). */
  embedding_model_id: string;
  chunking_config: Record<string, unknown> | null;
  retrieval_config: RetrievalConfig | null;
  owner_org_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface RetrievalConfig {
  top_k?: number;
  score_threshold?: number;
  [key: string]: unknown;
}

export type KbDocumentStatus =
  | "uploaded"
  | "extracting"
  | "chunking"
  | "embedding"
  | "ready"
  | "failed"
  | "purged"
  | string;

/** Mirrors backend DocumentRead: per-document ingest job is NOT included —
 *  job state lives only at GET /api/v1/kb/jobs/{job_id}. */
export interface KbDocument {
  id: string;
  kb_id: string;
  filename: string;
  mime: string;
  size_bytes: number;
  storage_uri?: string | null; // dropped from backend DocumentRead; tolerant read
  content_hash: string;
  version_no: number;
  status: KbDocumentStatus;
  error: string | null;
  provenance: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export type IngestStage =
  | "queued"
  | "upload"
  | "extract"
  | "chunk"
  | "embed"
  | "index"
  | "done"
  | "failed"
  | string;

/** Mirrors backend JobRead: `state` is a read alias of `stage`. */
export interface IngestJob {
  id: string;
  doc_id: string;
  stage: IngestStage;
  state: IngestStage;
  attempt: number;
  error: string | null;
  last_error: string | null;
  updated_at: string;
}

export type MigrationState =
  | "in_progress"
  | "validated"
  | "cut_over"
  | "rolled_back"
  | "retired"
  | string;

export interface EmbeddingMigration {
  state: MigrationState;
  to_model_id: string;
  total_chunks: number;
  indexed_chunks: number;
  validation?: { passed: boolean; detail?: string | null } | null;
}

export interface Citation {
  kb_id: string;
  doc_id: string;
  chunk_id: string;
  chunk_no: number | null;
  score: number;
  page_no: number | null;
  section: string | null;
  /** Null when refs_only: the caller may not view content. */
  text: string | null;
}

/** Mirrors backend RetrieveTestOut — citations only, never vectors. */
export interface RetrieveTestResult {
  kb_id: string;
  citations: Citation[];
  latency_ms: number;
  model_key: string;
  refs_only: boolean;
}

export interface KbPage<T> {
  items: T[];
  /** Opaque cursor for the next page; null when the backend has no more. */
  nextCursor: string | null;
}

export interface KbCreateInput {
  name: string;
  /** Required by backend KBIn (UUID of a registered embedding model). */
  embedding_model_id: string;
  chunking_config?: Record<string, unknown> | null;
  retrieval_config?: RetrievalConfig | null;
  owner_org_id?: string | null;
}

export interface KbUpdateInput {
  retrieval_config?: RetrievalConfig | null;
  chunking_config?: Record<string, unknown> | null;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Backend UUID fields (KBIn.embedding_model_id, MigrationStartIn.to_model_id). */
export function isUuid(value: string): boolean {
  return UUID_RE.test(value.trim());
}

/** Mirrors backend kb/service.py ALLOWED_MIMES + MAX_UPLOAD_BYTES (20 MiB). */
export const KB_ALLOWED_MIMES = [
  "text/plain",
  "text/markdown",
  "text/csv",
  "text/html",
  "application/pdf",
] as const;
export const KB_MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
const KB_ACCEPT_EXTS = [".txt", ".md", ".markdown", ".csv", ".html", ".htm", ".pdf"];

/** Client-side upload guard; returns the rejection message or null when OK. */
export function validateKbFile(file: File): string | null {
  if (file.size > KB_MAX_UPLOAD_BYTES) {
    return `“${file.name}” is ${(file.size / 1048576).toFixed(1)} MB — the limit is 20 MB.`;
  }
  const mime = (file.type || "").toLowerCase();
  const name = file.name.toLowerCase();
  const mimeOk = !mime || (KB_ALLOWED_MIMES as readonly string[]).includes(mime);
  const extOk = KB_ACCEPT_EXTS.some((ext) => name.endsWith(ext));
  if (!mimeOk || (mime === "" && !extOk)) {
    return `“${file.name}” isn't an accepted type (txt, md, csv, html, pdf).`;
  }
  return null;
}

/** Default retrieval config for the editor when the KB has none stored. */
export function defaultRetrievalConfig(): Required<Pick<RetrievalConfig, "top_k" | "score_threshold">> {
  return { top_k: 5, score_threshold: 0.0 };
}

/** Parse the retrieval-config editor textarea. Returns the config or a message. */
export function parseRetrievalConfig(
  raw: string,
): { config: RetrievalConfig | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { config: null, error: null };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { config: null, error: "Must be valid JSON." };
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return { config: null, error: "Must be a JSON object." };
  }
  const rec = parsed as Record<string, unknown>;
  if (rec.top_k !== undefined && (!Number.isInteger(rec.top_k) || (rec.top_k as number) < 1)) {
    return { config: null, error: "top_k must be a positive integer." };
  }
  if (
    rec.score_threshold !== undefined &&
    (typeof rec.score_threshold !== "number" || rec.score_threshold < 0 || rec.score_threshold > 1)
  ) {
    return { config: null, error: "score_threshold must be between 0 and 1." };
  }
  return { config: rec as RetrievalConfig, error: null };
}

/** Migration backfill progress as 0..1, or null when the total is unknown. */
export function migrationProgress(
  m: Pick<EmbeddingMigration, "state" | "total_chunks" | "indexed_chunks"> | null | undefined,
): number | null {
  if (!m || m.total_chunks <= 0) return null;
  return Math.min(1, Math.max(0, m.indexed_chunks / m.total_chunks));
}

/** Terminal ingest stages stop polling; everything else keeps polling. */
export function isIngestTerminal(state: string): boolean {
  return state === "done" || state === "failed";
}

export function isKbStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** True when the backend has no KB routes yet (or the row is oracle-hidden). */
export function isKbUnavailable(error: unknown): boolean {
  return isKbStatus(error, 404);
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

async function listPaged<T>(path: string): Promise<KbPage<T>> {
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

export interface KbListParams {
  limit?: number;
  cursor?: string;
  /** Org scope filter (backend list_kbs `owner_org_id`); omit for personal. */
  owner_org_id?: string;
}

export function listKbs(params: KbListParams = {}): Promise<KbPage<KnowledgeBase>> {
  return listPaged<KnowledgeBase>(
    `${KB_BASE}${pageQuery({
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
      owner_org_id: params.owner_org_id ?? undefined,
    })}`,
  );
}

export function getKb(id: string): Promise<KnowledgeBase> {
  return apiRequest<KnowledgeBase>(`${KB_BASE}/${encodeURIComponent(id)}`);
}

export function createKb(body: KbCreateInput): Promise<KnowledgeBase> {
  return apiRequest<KnowledgeBase>(KB_BASE, { method: "POST", body: JSON.stringify(body) });
}

export function updateKb(id: string, body: KbUpdateInput): Promise<KnowledgeBase> {
  return apiRequest<KnowledgeBase>(`${KB_BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteKb(id: string): Promise<void> {
  return apiRequest<void>(`${KB_BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export interface DocumentListParams {
  status?: string;
  limit?: number;
  cursor?: string;
}

export function listKbDocuments(
  kbId: string,
  params: DocumentListParams = {},
): Promise<KbPage<KbDocument>> {
  return listPaged<KbDocument>(
    `${KB_BASE}/${encodeURIComponent(kbId)}/documents${pageQuery({
      status: params.status ?? undefined,
      limit: params.limit ?? 50,
      cursor: params.cursor ?? undefined,
    })}`,
  );
}

export interface DocumentUploadResult {
  document_id: string;
  version_no: number;
  job_id: string;
  status: string;
}

/** Multipart upload with an Idempotency-Key so retried uploads replay safely. */
export async function uploadKbDocument(kbId: string, file: File): Promise<DocumentUploadResult> {
  const token = getAccessToken();
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    headers["Idempotency-Key"] = crypto.randomUUID();
  }
  const form = new FormData();
  form.append("file", file, file.name);
  const res = await fetch(`${apiUrl(KB_BASE)}/${encodeURIComponent(kbId)}/documents`, {
    method: "POST",
    headers,
    credentials: "include",
    cache: "no-store",
    body: form,
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    let data: unknown = body;
    try {
      data = JSON.parse(body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, res.statusText, data, `upload ${file.name} -> ${res.status}`);
  }
  return (await res.json()) as DocumentUploadResult;
}

export interface ReindexResult {
  document_id: string;
  job_id: string;
  status: string;
}

/** Backend reindex route takes no body — it replays the KB's pinned config. */
export function reindexKbDocument(kbId: string, docId: string): Promise<ReindexResult> {
  return apiRequest(
    `${KB_BASE}/${encodeURIComponent(kbId)}/documents/${encodeURIComponent(docId)}/reindex`,
    { method: "POST" },
  );
}

export function deleteKbDocument(kbId: string, docId: string): Promise<void> {
  return apiRequest<void>(
    `${KB_BASE}/${encodeURIComponent(kbId)}/documents/${encodeURIComponent(docId)}`,
    { method: "DELETE" },
  );
}

export function getIngestJob(jobId: string): Promise<IngestJob> {
  return apiRequest<IngestJob>(`${KB_BASE}/jobs/${encodeURIComponent(jobId)}`);
}

export function getEmbeddingMigration(kbId: string): Promise<EmbeddingMigration> {
  return apiRequest<EmbeddingMigration>(
    `${KB_BASE}/${encodeURIComponent(kbId)}/embedding-migration`,
  );
}

export function startEmbeddingMigration(kbId: string, to_model_id: string): Promise<EmbeddingMigration> {
  return apiRequest(`${KB_BASE}/${encodeURIComponent(kbId)}/embedding-migration`, {
    method: "POST",
    body: JSON.stringify({ to_model_id }),
  });
}

export function cutoverEmbeddingMigration(kbId: string): Promise<EmbeddingMigration> {
  return apiRequest(`${KB_BASE}/${encodeURIComponent(kbId)}/embedding-migration/cutover`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function rollbackEmbeddingMigration(kbId: string): Promise<EmbeddingMigration> {
  return apiRequest(`${KB_BASE}/${encodeURIComponent(kbId)}/embedding-migration/rollback`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function retireEmbeddingMigration(kbId: string): Promise<EmbeddingMigration> {
  return apiRequest(`${KB_BASE}/${encodeURIComponent(kbId)}/embedding-migration/retire`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function retrieveTest(
  kbId: string,
  body: { query: string; top_k?: number; score_threshold?: number },
): Promise<RetrieveTestResult> {
  return apiRequest<RetrieveTestResult>(
    `${KB_BASE}/${encodeURIComponent(kbId)}/retrieve-test`,
    { method: "POST", body: JSON.stringify(body) },
  );
}
