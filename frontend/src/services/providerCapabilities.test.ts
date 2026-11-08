import { describe, expect, it } from "vitest";
import { ApiError } from "@/services/api";
import {
  DEFAULT_PROBE_TEXT,
  EMBEDDING_DEFAULT_PATH,
  EMBEDDING_MODELS_PATH,
  MAX_PROBE_CHARS,
  deploymentRefStatus,
  embeddingModelPath,
  embeddingTestPath,
  isCapabilityUnavailable,
} from "./providerCapabilities";

describe("embedding registry paths", () => {
  it("targets the real /embedding-models routes with encoded keys", () => {
    expect(EMBEDDING_MODELS_PATH).toBe("/api/v1/embedding-models");
    expect(EMBEDDING_DEFAULT_PATH).toBe("/api/v1/embedding-models/default");
    expect(embeddingModelPath("some-id")).toBe("/api/v1/embedding-models/some-id");
    expect(embeddingTestPath("openai/text-embedding-3-large")).toBe(
      "/api/v1/embedding-models/openai%2Ftext-embedding-3-large/test",
    );
  });

  it("probe default fits the backend TEST_TEXT_MAX_CHARS cap", () => {
    expect(DEFAULT_PROBE_TEXT.trim().length).toBeGreaterThan(0);
    expect(DEFAULT_PROBE_TEXT.length).toBeLessThanOrEqual(MAX_PROBE_CHARS);
    expect(MAX_PROBE_CHARS).toBe(2000);
  });
});

describe("deploymentRefStatus", () => {
  it("never exposes the raw value — presence only", () => {
    expect(deploymentRefStatus({ deployment_ref: null })).toBe("redacted");
    expect(deploymentRefStatus({ deployment_ref: "https://secret.internal" })).toBe("configured");
  });
});

describe("isCapabilityUnavailable", () => {
  it("treats 404/403 as unavailable, real failures (401/422/503/500) as errors", () => {
    expect(isCapabilityUnavailable(new ApiError(404, "x", null, "m"))).toBe(true);
    expect(isCapabilityUnavailable(new ApiError(403, "x", null, "m"))).toBe(true);
    expect(isCapabilityUnavailable(new ApiError(401, "x", null, "m"))).toBe(false);
    expect(isCapabilityUnavailable(new ApiError(422, "x", null, "m"))).toBe(false);
    expect(isCapabilityUnavailable(new ApiError(503, "x", null, "m"))).toBe(false);
    expect(isCapabilityUnavailable(new ApiError(500, "x", null, "m"))).toBe(false);
    expect(isCapabilityUnavailable(new Error("net"))).toBe(false);
  });
});
