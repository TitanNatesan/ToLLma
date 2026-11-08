/**
 * Platform embedding-registry client (embedding models + test probe).
 *
 * Real backend only: `GET /api/v1/embedding-models` (list), `GET /{id}`,
 * `GET /default` (platform default from server config), and
 * `POST /{model_key}/test {"text"}` → `{dims, latency_ms, model_key}`
 * (session cookie; 401/404/422/503 coded; never vectors). Reads are
 * session-gated, writes are platform-admin-gated. The browser never touches
 * the internal inference token — the probe reuses the server engine.
 *
 * `deployment_ref` is nulled for non-admins: the UI renders a
 * "redacted"/"configured" presence badge and never the raw value.
 *
 * Gaps — no backend route, so no client fallback (reported, not invented):
 * - No per-provider embedding assignment (the registry is platform-global).
 * - No per-provider OCR config and no OCR probe (OCR is the platform
 *   extractor; `supports_ocr_extraction` is a chat-model flag, not a route).
 * - No "set platform default" route (the default is server config
 *   `embedding_platform_default`); row PATCH edits fields, not the pointer.
 */

import { ApiError, apiRequest } from "@/services/api";

export const EMBEDDING_MODELS_PATH = "/api/v1/embedding-models";
export const EMBEDDING_DEFAULT_PATH = `${EMBEDDING_MODELS_PATH}/default`;
export const embeddingModelPath = (id: string) =>
  `${EMBEDDING_MODELS_PATH}/${encodeURIComponent(id)}`;
export const embeddingTestPath = (modelKey: string) =>
  `${EMBEDDING_MODELS_PATH}/${encodeURIComponent(modelKey)}/test`;

/** Backend probe cap (`TEST_TEXT_MAX_CHARS`): one tiny input. */
export const MAX_PROBE_CHARS = 2000;
export const DEFAULT_PROBE_TEXT = "The quick brown fox";

export interface EmbeddingModel {
  id: string;
  model_key: string;
  provider: string;
  version: string;
  /** Connection detail — null for non-admins; never rendered raw. */
  deployment_ref: string | null;
  /** Null until verified; the test probe reports the live width. */
  dimensions: number | null;
  modalities: string[];
  metric: string;
  encoding_format: string;
  query_prefix: string;
  doc_prefix: string;
  normalize: boolean;
  max_input_chars: number | null;
  max_batch: number | null;
  scope: string;
  status: string;
  is_active: boolean;
  price_per_million: number | string;
  created_at: string;
  updated_at: string;
}

/** Probe result: dims + latency only — vectors never leave the server. */
export interface EmbeddingTestResult {
  dims: number;
  latency_ms: number;
  model_key: string;
}

/** 404/403 on a registry read means "not available", not a crash. */
export function isCapabilityUnavailable(error: unknown): boolean {
  return (
    error instanceof ApiError && (error.status === 404 || error.status === 403)
  );
}

/** Presence only — the raw `deployment_ref` value must never render. */
export function deploymentRefStatus(model: Pick<EmbeddingModel, "deployment_ref">): "redacted" | "configured" {
  return model.deployment_ref == null ? "redacted" : "configured";
}

async function getOrNull<T>(path: string): Promise<T | null> {
  try {
    return await apiRequest<T>(path);
  } catch (e) {
    if (isCapabilityUnavailable(e)) return null;
    throw e;
  }
}

/** Platform-global registry (null when the route/rows aren't visible). */
export function listEmbeddingModels(): Promise<EmbeddingModel[] | null> {
  return getOrNull<EmbeddingModel[]>(EMBEDDING_MODELS_PATH);
}

export function getEmbeddingModel(id: string): Promise<EmbeddingModel | null> {
  return getOrNull<EmbeddingModel>(embeddingModelPath(id));
}

/** Platform default model, resolved server-side from config (404 → null). */
export function getEmbeddingDefault(): Promise<EmbeddingModel | null> {
  return getOrNull<EmbeddingModel>(EMBEDDING_DEFAULT_PATH);
}

/** Session-authed probe: 404 unknown key, 422 bad text/capability,
 *  503 inactive/unverified — all surface to the caller, never swallowed. */
export function testEmbeddingModel(modelKey: string, text = DEFAULT_PROBE_TEXT): Promise<EmbeddingTestResult> {
  return apiRequest<EmbeddingTestResult>(embeddingTestPath(modelKey), {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}
