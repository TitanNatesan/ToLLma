import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api";
import * as mod from "./embeddingService";
import {
  benchmarkEmbedding,
  downloadEmbeddingModel,
  downloadFraction,
  formatBytes,
  formatDimsChange,
  getEmbeddingStatus,
  isEmbeddingUnavailable,
  isSwitchingLifecycle,
  listEmbeddingCatalog,
  listEmbeddingDownloads,
  normalizeBenchmarkResult,
  normalizeCapabilities,
  normalizeDownloadEntries,
  planEmbeddingConfig,
  planRequiresExplicitConfirm,
  switchEmbeddingModel,
  type ServicePlanRead,
} from "./embeddingService";

afterEach(() => {
  vi.unstubAllGlobals();
  delete process.env.BACKEND_URL;
  delete process.env.NEXT_PUBLIC_API_URL;
});

function stubJson(payload: unknown, status = 200) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
  return fetchMock;
}

const STATUS = {
  embd: { model_id: "BAAI/bge-small-en-v1.5", revision: "r1", dimensions: 384, lifecycle: "READY" },
  platform_default: "BAAI/bge-small-en-v1.5",
  active_model: {
    model_id: "BAAI/bge-small-en-v1.5", revision: "r1", dimensions: 384,
    lifecycle: "READY", runtime: "st", device: "cpu", precision: "fp32",
  },
  kb_pins: [],
  catalog_error: null,
};

const CATALOG = [
  {
    model_id: "BAAI/bge-small-en-v1.5", revision: "r1", dims: 384, downloaded: true,
    capabilities: ["text_embedding"],
  },
];

const PLAN: ServicePlanRead = {
  model_id: "Qwen/Qwen3-Embedding-8B",
  revision: "q1",
  dimensions: 2048,
  dimensions_source: "catalog",
  dimensions_changed: true,
  re_embedding_needed: true,
  affected_collections: ["kb_chunks"],
  device: null,
  precision: null,
  batch_size: null,
  concurrency: null,
  normalize: true,
  applied: false,
};

describe("embedding-service request shapes (live backend contract)", () => {
  it("GETs status from the exact contract path", async () => {
    const fetchMock = stubJson(STATUS);
    await getEmbeddingStatus();
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api:8000/api/v1/embedding-service/status",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("GETs the model catalog from the exact contract path", async () => {
    const fetchMock = stubJson(CATALOG);
    await listEmbeddingCatalog();
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api:8000/api/v1/embedding-service/models",
      expect.anything(),
    );
  });

  it("PUTs config with the full body and reads the flat plan (no {plan} wrapper)", async () => {
    const fetchMock = stubJson(PLAN);
    const body = { model_id: "m", revision: "r1", device: "cpu", precision: "fp32", batch_size: 32, concurrency: 2, normalize: true };
    const plan = await planEmbeddingConfig(body);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(fetchMock.mock.calls[0][0]).toBe("http://api:8000/api/v1/embedding-service/config");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body as string)).toEqual(body);
    expect(plan.model_id).toBe("Qwen/Qwen3-Embedding-8B");
    expect(plan.dimensions).toBe(2048);
  });

  it("POSTs switch with model_id + revision only", async () => {
    const fetchMock = stubJson({
      model_id: "b", revision: "r", dimensions: 1, registry_model_key: "b",
      registry_row_id: "00000000-0000-0000-0000-000000000000",
      platform_default: "a", previous_active: {},
    });
    await switchEmbeddingModel({ model_id: "b", revision: "r" });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api:8000/api/v1/embedding-service/switch");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ model_id: "b", revision: "r" });
  });

  it("POSTs download and GETs downloads with the {result} wrapper", async () => {
    const fetchMock = stubJson({ result: { state: "queued" } });
    const dl = await downloadEmbeddingModel({ model_id: "m" });
    expect(fetchMock.mock.calls[0][0]).toBe("http://api:8000/api/v1/embedding-service/download");
    expect(dl.result).toEqual({ state: "queued" });

    stubJson({ result: [] });
    const dls = await listEmbeddingDownloads();
    expect(fetch).toHaveBeenCalledWith(
      "http://api:8000/api/v1/embedding-service/downloads",
      expect.anything(),
    );
    expect(dls.result).toEqual([]);
  });

  it("POSTs benchmark with {model_id?, inputs} (backend forwards inputs end-to-end)", async () => {
    const fetchMock = stubJson({ result: { dims: 384 } });
    await benchmarkEmbedding({ model_id: "m", inputs: ["hi"] });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api:8000/api/v1/embedding-service/benchmark");
    expect(JSON.parse(init.body as string)).toEqual({ model_id: "m", inputs: ["hi"] });
  });
});

describe("plan gating helpers (flat ServicePlanRead)", () => {
  const base: ServicePlanRead = { ...PLAN, dimensions_changed: false, re_embedding_needed: false };

  it("requires explicit confirm for dims changes or re-embedding", () => {
    expect(planRequiresExplicitConfirm(base)).toBe(false);
    expect(planRequiresExplicitConfirm({ ...base, dimensions_changed: true })).toBe(true);
    expect(planRequiresExplicitConfirm({ ...base, re_embedding_needed: true })).toBe(true);
    expect(planRequiresExplicitConfirm({ ...base, dimensions_changed: null })).toBe(false);
  });

  it("formats dims change against the live width, null when widths match / unknown", () => {
    expect(formatDimsChange(base, 384)).toBeNull();
    expect(formatDimsChange({ ...base, dimensions_changed: true, dimensions: 1024 }, 384)).toBe("384 → 1024");
    expect(formatDimsChange({ ...base, dimensions_changed: true, dimensions: 384 }, 384)).toBeNull();
    expect(formatDimsChange({ ...base, dimensions_changed: true, dimensions: null }, 384)).toBeNull();
    expect(formatDimsChange({ ...base, dimensions_changed: true, dimensions: 1024 }, null)).toBeNull();
  });
});

describe("capability normalization (live string lists + legacy boolean maps)", () => {
  it("reads the live string-list shape, image alias included", () => {
    expect(normalizeCapabilities(["text_embedding"])).toEqual(
      { text_embedding: true, image_embedding: false, multimodal: false });
    expect(normalizeCapabilities(["text_embedding", "image", "multimodal"])).toEqual(
      { text_embedding: true, image_embedding: true, multimodal: true });
    expect(normalizeCapabilities(["TEXT_EMBEDDING"])).toEqual(
      { text_embedding: true, image_embedding: false, multimodal: false });
  });

  it("still reads legacy boolean maps, nulls the unknown", () => {
    expect(normalizeCapabilities({ text_embedding: true, image_embedding: false, multimodal: false })).toEqual(
      { text_embedding: true, image_embedding: false, multimodal: false });
    expect(normalizeCapabilities({ dims: 384 })).toBeNull();
    expect(normalizeCapabilities([])).toBeNull();
    expect(normalizeCapabilities(null)).toBeNull();
    expect(normalizeCapabilities("text_embedding")).toBeNull();
  });
});

describe("result-wrapper normalization (no invented data)", () => {
  it("passes arrays through, unwraps items/downloads/results, wraps lone entries", () => {
    const entry = { model_id: "m", status: "downloading" };
    expect(normalizeDownloadEntries([entry])).toEqual([entry]);
    expect(normalizeDownloadEntries({ items: [entry] })).toEqual([entry]);
    expect(normalizeDownloadEntries({ downloads: [entry] })).toEqual([entry]);
    expect(normalizeDownloadEntries(entry)).toEqual([entry]);
    expect(normalizeDownloadEntries({})).toEqual([]);
    expect(normalizeDownloadEntries(null)).toEqual([]);
  });

  it("reads structured benchmark numbers, nulls the rest", () => {
    expect(normalizeBenchmarkResult({ per_input_ms: [1, 2], batch_ms: 3, dims: 384, device: "cpu" }))
      .toEqual({ perInputMs: [1, 2], batchMs: 3, dims: 384, device: "cpu" });
    expect(normalizeBenchmarkResult({ other: 1 }))
      .toEqual({ perInputMs: null, batchMs: null, dims: null, device: null });
    expect(normalizeBenchmarkResult(null))
      .toEqual({ perInputMs: null, batchMs: null, dims: null, device: null });
  });
});

describe("download progress honesty (no invented percentages)", () => {
  it("returns a fraction only when both byte counts are known", () => {
    expect(downloadFraction({ model_id: "m", status: "downloading", bytes_done: 50, bytes_total: 100 })).toBe(0.5);
    expect(downloadFraction({ model_id: "m", status: "downloading" })).toBeNull();
    expect(downloadFraction({ model_id: "m", status: "downloading", bytes_done: 50 })).toBeNull();
    expect(downloadFraction({ model_id: "m", status: "downloading", bytes_total: 100 })).toBeNull();
    expect(downloadFraction({ model_id: "m", status: "downloading", bytes_done: 1, bytes_total: 0 })).toBeNull();
  });

  it("formats bytes, null-safe", () => {
    expect(formatBytes(null)).toBeNull();
    expect(formatBytes(undefined)).toBeNull();
    expect(formatBytes(Number.NaN)).toBeNull();
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
  });
});

describe("lifecycle + availability", () => {
  it("treats every non-READY lifecycle as busy (LOADING/SWITCHING/DOWNLOADING/FAILED/DEGRADED/…)", () => {
    for (const l of ["LOADING", "SWITCHING", "DOWNLOADING", "FAILED", "DEGRADED", "ERROR", "switching"]) {
      expect(isSwitchingLifecycle(l)).toBe(true);
    }
    expect(isSwitchingLifecycle("READY")).toBe(false);
    expect(isSwitchingLifecycle("ready")).toBe(false);
  });

  it("treats 404/403 as unavailable, never 401/500", () => {
    expect(isEmbeddingUnavailable(new ApiError(404, "x", null, "m"))).toBe(true);
    expect(isEmbeddingUnavailable(new ApiError(403, "x", null, "m"))).toBe(true);
    expect(isEmbeddingUnavailable(new ApiError(401, "x", null, "m"))).toBe(false);
    expect(isEmbeddingUnavailable(new ApiError(500, "x", null, "m"))).toBe(false);
  });
});

describe("no mock data (backend is live — errors surface honestly)", () => {
  it("exports no MOCK_* fixtures or mock plan helpers", () => {
    for (const key of Object.keys(mod)) {
      expect(key.startsWith("MOCK_")).toBe(false);
    }
    expect("MOCK_EMBEDDING_STATUS" in mod).toBe(false);
    expect("MOCK_EMBEDDING_CATALOG" in mod).toBe(false);
    expect("mockPlanFor" in mod).toBe(false);
    expect("EMBEDDING_MOCK_ACTIVE" in mod).toBe(false);
  });
});
