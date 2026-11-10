/**
 * Model-agnostic embedding-service mgmt client (admin-only).
 *
 * Backend contract (EXACT paths/methods/bodies — mirrors
 * backend/src/tollms/api/embedding_service/{router,schemas,service}.py):
 * - GET    /api/v1/embedding-service/status    → ServiceStatusRead
 * - GET    /api/v1/embedding-service/models    → catalog EmbeddingCatalogModel[]
 *          (sibling-added; a 404 falls back to manual repo-id entry, never mocks)
 * - PUT    /api/v1/embedding-service/config    → ServicePlanRead (flat, applies nothing)
 * - POST   /api/v1/embedding-service/switch    → SwitchRead
 * - POST   /api/v1/embedding-service/download  → DownloadRead { result }
 * - GET    /api/v1/embedding-service/downloads → DownloadsRead { result }
 * - POST   /api/v1/embedding-service/benchmark → BenchmarkRead { result }
 *          (body { model_id?, inputs? } — backend forwards `inputs` end-to-end)
 *
 * Reads use the shared apiRequest (credentials:include, 401→refresh, 4xx-no-retry
 * via the global QueryProvider). Writes surface the backend message untouched.
 */

import { ApiError, apiRequest } from "@/services/api";

export const EMBEDDING_SERVICE_BASE = "/api/v1/embedding-service";
const STATUS_PATH = `${EMBEDDING_SERVICE_BASE}/status`;
const MODELS_PATH = `${EMBEDDING_SERVICE_BASE}/models`;
const CONFIG_PATH = `${EMBEDDING_SERVICE_BASE}/config`;
const SWITCH_PATH = `${EMBEDDING_SERVICE_BASE}/switch`;
const DOWNLOAD_PATH = `${EMBEDDING_SERVICE_BASE}/download`;
const DOWNLOADS_PATH = `${EMBEDDING_SERVICE_BASE}/downloads`;
const BENCHMARK_PATH = `${EMBEDDING_SERVICE_BASE}/benchmark`;

export interface EmbeddingCapabilities {
  text_embedding: boolean;
  image_embedding: boolean;
  multimodal: boolean;
}

/** Upstream capability wire shape. The live deployment reports a string list
 *  (e.g. `["text_embedding"]`, or `["text_embedding", "image", "multimodal"]`
 *  for joint models); older fakes used a boolean map. Both normalize via
 *  `normalizeCapabilities` — never read either shape directly. */
export type RawCapabilities =
  | string[]
  | { [key: string]: unknown }
  | null
  | undefined;

export interface EmbeddingActiveModel {
  model_id: string;
  revision: string | null;
  dimensions: number;
  lifecycle: string;
  runtime: string | null;
  device: string | null;
  precision: string | null;
}

export interface EmbeddingKbPin {
  model_key: string | null;
  dimensions: number | null;
  kb_count: number;
  collections: string[];
}

/** GET /status → ServiceStatusRead. `embd` is the raw upstream status dict
 *  (model_id, revision, dimensions, lifecycle, runtime, device, precision,
 *  plus whatever extras the deployment reports — read defensively). */
export interface EmbeddingServiceStatus {
  embd: Record<string, unknown>;
  platform_default: string;
  active_model: EmbeddingActiveModel;
  kb_pins: EmbeddingKbPin[];
  catalog_error: string | null;
}

export interface EmbeddingCatalogModel {
  model_id: string;
  revision: string | null;
  dims: number | null;
  downloaded: boolean;
  capabilities: RawCapabilities;
}

export interface EmbeddingConfigRequest {
  model_id: string;
  revision?: string | null;
  device?: string | null;
  precision?: string | null;
  batch_size?: number | null;
  concurrency?: number | null;
  normalize?: boolean;
}

/** PUT /config → ServicePlanRead (flat dry-run plan, applies nothing). */
export interface ServicePlanRead {
  model_id: string;
  revision: string | null;
  dimensions: number | null;
  dimensions_source: string;
  dimensions_changed: boolean | null;
  re_embedding_needed: boolean;
  affected_collections: string[];
  device: string | null;
  precision: string | null;
  batch_size: number | null;
  concurrency: number | null;
  normalize: boolean | null;
  applied: boolean;
}

/** POST /switch → SwitchRead. */
export interface SwitchRead {
  model_id: string;
  revision: string | null;
  dimensions: number;
  registry_model_key: string;
  registry_row_id: string;
  platform_default: string;
  previous_active: Record<string, unknown>;
}

/** POST /download → DownloadRead; GET /downloads → DownloadsRead.
 *  Both wrap an opaque upstream payload in `result`. */
export interface DownloadRead {
  result: Record<string, unknown>;
}

export interface DownloadsRead {
  result: unknown;
}

/** POST /benchmark → BenchmarkRead (opaque upstream payload in `result`). */
export interface BenchmarkRead {
  result: Record<string, unknown>;
}

export interface BenchmarkRequest {
  model_id?: string | null;
  inputs: string[];
}

/** A single download entry, when the result payload exposes one. Unknown
 *  extra keys are preserved for display; byte counts stay optional. */
export interface DownloadEntry {
  model_id?: string;
  status?: string;
  bytes_done?: number | null;
  bytes_total?: number | null;
  [key: string]: unknown;
}

/** 404/403 on these admin reads means "not available", not a crash. */
export function isEmbeddingUnavailable(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 403);
}

/** Any non-READY lifecycle is a busy/failed state: the config form stays
 *  disabled until the service settles (LOADING, SWITCHING, DOWNLOADING,
 *  FAILED, DEGRADED, ERROR, …). */
export function isSwitchingLifecycle(lifecycle: string): boolean {
  return lifecycle.toUpperCase() !== "READY";
}

/** Backend-supported option lists. Entries the deployment rejects (422)
 *  are disabled here instead of failing late — labels say why. */
export interface EnumOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export const EMBEDDING_DEVICE_OPTIONS: EnumOption[] = [
  { value: "", label: "Backend default" },
  { value: "cpu", label: "cpu" },
  { value: "cuda", label: "cuda (unsupported by this deployment)", disabled: true },
];

export const EMBEDDING_PRECISION_OPTIONS: EnumOption[] = [
  { value: "", label: "Backend default" },
  { value: "float32", label: "float32" },
  { value: "float16", label: "float16" },
  { value: "bfloat16", label: "bfloat16" },
  { value: "int8", label: "int8 (unsupported by this deployment)", disabled: true },
];

export const EMBEDDING_BATCH_OPTIONS: EnumOption[] = [
  { value: "", label: "Backend default" },
  { value: "8", label: "8" },
  { value: "16", label: "16" },
  { value: "32", label: "32" },
  { value: "64", label: "64" },
  { value: "128", label: "128" },
];

export const EMBEDDING_CONCURRENCY_OPTIONS: EnumOption[] = [
  { value: "", label: "Backend default" },
  { value: "1", label: "1" },
  { value: "2", label: "2" },
  { value: "4", label: "4" },
  { value: "8", label: "8" },
];

export function getEmbeddingStatus(): Promise<EmbeddingServiceStatus> {
  return apiRequest<EmbeddingServiceStatus>(STATUS_PATH);
}

export function listEmbeddingCatalog(): Promise<EmbeddingCatalogModel[]> {
  return apiRequest<EmbeddingCatalogModel[]>(MODELS_PATH);
}

/** Dry-run: returns the flat service plan (modal content), applies nothing. */
export function planEmbeddingConfig(body: EmbeddingConfigRequest): Promise<ServicePlanRead> {
  return apiRequest<ServicePlanRead>(CONFIG_PATH, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

export function switchEmbeddingModel(body: { model_id: string; revision?: string | null }): Promise<SwitchRead> {
  return apiRequest<SwitchRead>(SWITCH_PATH, { method: "POST", body: JSON.stringify(body) });
}

export function downloadEmbeddingModel(body: { model_id: string; revision?: string | null }): Promise<DownloadRead> {
  return apiRequest<DownloadRead>(DOWNLOAD_PATH, { method: "POST", body: JSON.stringify(body) });
}

export function listEmbeddingDownloads(): Promise<DownloadsRead> {
  return apiRequest<DownloadsRead>(DOWNLOADS_PATH);
}

export function benchmarkEmbedding(body: BenchmarkRequest): Promise<BenchmarkRead> {
  return apiRequest<BenchmarkRead>(BENCHMARK_PATH, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/**
 * Normalize the upstream capability wire shape to badge booleans.
 * String lists match case-insensitively (`"image"` counts as image
 * support); boolean maps pass through; anything else → null (unknown).
 */
export function normalizeCapabilities(raw: unknown): EmbeddingCapabilities | null {
  if (Array.isArray(raw)) {
    const seen = new Set(
      raw.filter((v): v is string => typeof v === "string").map((v) => v.toLowerCase()),
    );
    if (seen.size === 0) return null;
    return {
      text_embedding: seen.has("text_embedding"),
      image_embedding: seen.has("image_embedding") || seen.has("image"),
      multimodal: seen.has("multimodal"),
    };
  }
  if (typeof raw === "object" && raw !== null) {
    const c = raw as Record<string, unknown>;
    if (typeof c.text_embedding !== "boolean") return null;
    return {
      text_embedding: c.text_embedding,
      image_embedding: c.image_embedding === true,
      multimodal: c.multimodal === true,
    };
  }
  return null;
}

// --- Pure plan helpers (unit-tested, no DOM) -------------------------------

/** True when the plan changes vector width or forces re-embedding: the
 *  confirmation modal must require an explicit checkbox ack. */
export function planRequiresExplicitConfirm(plan: ServicePlanRead): boolean {
  return plan.dimensions_changed === true || plan.re_embedding_needed;
}

/** "768 → 1024", or null when widths match / are unknown. */
export function formatDimsChange(plan: ServicePlanRead, currentDimensions: number | null): string | null {
  if (plan.dimensions_changed !== true) return null;
  if (typeof currentDimensions !== "number" || typeof plan.dimensions !== "number") return null;
  if (plan.dimensions === currentDimensions) return null;
  return `${currentDimensions} → ${plan.dimensions}`;
}

/**
 * Normalize the opaque downloads `result` into listable entries without
 * inventing data: arrays pass through, `{ items|downloads|results: [] }`
 * wrappers unwrap, a lone entry-shaped object wraps, else empty.
 */
export function normalizeDownloadEntries(result: unknown): DownloadEntry[] {
  const asEntry = (v: unknown): DownloadEntry | null =>
    typeof v === "object" && v !== null && !Array.isArray(v) ? (v as DownloadEntry) : null;
  if (Array.isArray(result)) return result.map(asEntry).filter((e): e is DownloadEntry => e !== null);
  const obj = asEntry(result);
  if (!obj) return [];
  for (const key of ["items", "downloads", "results"] as const) {
    const inner = (obj as Record<string, unknown>)[key];
    if (Array.isArray(inner)) return normalizeDownloadEntries(inner);
  }
  return obj.model_id !== undefined || obj.status !== undefined ? [obj] : [];
}

/** Structured benchmark numbers when the result payload exposes them. */
export interface BenchmarkSummary {
  perInputMs: number[] | null;
  batchMs: number | null;
  dims: number | null;
  device: string | null;
}

export function normalizeBenchmarkResult(result: Record<string, unknown> | null | undefined): BenchmarkSummary {
  const empty: BenchmarkSummary = { perInputMs: null, batchMs: null, dims: null, device: null };
  if (!result || typeof result !== "object") return empty;
  const per = result.per_input_ms;
  const perInputMs = Array.isArray(per) && per.every((v) => typeof v === "number") ? (per as number[]) : null;
  return {
    perInputMs,
    batchMs: typeof result.batch_ms === "number" ? result.batch_ms : null,
    dims: typeof result.dims === "number" ? result.dims : null,
    device: typeof result.device === "string" ? result.device : null,
  };
}

/**
 * Download progress without inventing numbers: fraction only when both
 * byte counts are known positive numbers, else null (indeterminate UI).
 */
export function downloadFraction(item: DownloadEntry): number | null {
  const { bytes_done: done, bytes_total: total } = item;
  if (typeof done !== "number" || typeof total !== "number" || total <= 0 || done < 0) return null;
  return Math.min(1, done / total);
}

/** Human bytes, null-safe (unknown → null, never "NaN"). */
export function formatBytes(n: number | null | undefined): string | null {
  if (typeof n !== "number" || !Number.isFinite(n) || n < 0) return null;
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let u = 0;
  while (v >= 1024 && u < units.length - 1) {
    v /= 1024;
    u += 1;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[u]}`;
}
