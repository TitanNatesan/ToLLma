import { describe, expect, it } from "vitest";
import { ApiError } from "@/services/api";
import {
  defaultRetrievalConfig,
  isIngestTerminal,
  isKbUnavailable,
  isUuid,
  migrationProgress,
  parseRetrievalConfig,
  validateKbFile,
} from "./knowledge";

describe("parseRetrievalConfig", () => {
  it("accepts a full config object", () => {
    const { config, error } = parseRetrievalConfig('{"top_k": 8, "score_threshold": 0.5}');
    expect(error).toBeNull();
    expect(config).toEqual({ top_k: 8, score_threshold: 0.5 });
  });

  it("treats blank input as no config (keep stored)", () => {
    expect(parseRetrievalConfig("  ")).toEqual({ config: null, error: null });
  });

  it("rejects invalid JSON, arrays, and out-of-range values", () => {
    expect(parseRetrievalConfig("{oops").error).toBe("Must be valid JSON.");
    expect(parseRetrievalConfig("[1,2]").error).toBe("Must be a JSON object.");
    expect(parseRetrievalConfig('{"top_k": 0}').error).toContain("top_k");
    expect(parseRetrievalConfig('{"top_k": 2.5}').error).toContain("top_k");
    expect(parseRetrievalConfig('{"score_threshold": 2}').error).toContain("score_threshold");
  });

  it("passes through extra keys untouched", () => {
    const { config, error } = parseRetrievalConfig('{"top_k": 3, "rerank": true}');
    expect(error).toBeNull();
    expect(config).toEqual({ top_k: 3, rerank: true });
  });
});

describe("defaultRetrievalConfig", () => {
  it("returns sane editor defaults", () => {
    expect(defaultRetrievalConfig()).toEqual({ top_k: 5, score_threshold: 0.0 });
  });
});

describe("migrationProgress", () => {
  it("computes a clamped 0..1 fraction, null when total unknown", () => {
    expect(migrationProgress({ state: "backfilling", total_chunks: 10, indexed_chunks: 4 })).toBe(0.4);
    expect(migrationProgress({ state: "backfilling", total_chunks: 10, indexed_chunks: 99 })).toBe(1);
    expect(migrationProgress({ state: "idle", total_chunks: 0, indexed_chunks: 0 })).toBeNull();
    expect(migrationProgress(null)).toBeNull();
    expect(migrationProgress(undefined)).toBeNull();
  });
});

describe("isIngestTerminal", () => {
  it("stops polling on done/failed only (backend JOB_TERMINAL)", () => {
    expect(isIngestTerminal("done")).toBe(true);
    expect(isIngestTerminal("failed")).toBe(true);
    expect(isIngestTerminal("queued")).toBe(false);
    expect(isIngestTerminal("index")).toBe(false);
  });
});

describe("isUuid", () => {
  it("accepts canonical UUIDs and rejects model keys", () => {
    expect(isUuid("123e4567-e89b-12d3-a845-426614174000")).toBe(true);
    expect(isUuid("e5-large-v2")).toBe(false);
    expect(isUuid("")).toBe(false);
    expect(isUuid("  123e4567-e89b-12d3-a845-426614174000  ")).toBe(true);
  });
});

describe("validateKbFile", () => {
  const file = (name: string, size: number, type: string) => ({ name, size, type }) as File;
  it("accepts listed mimes under the size cap", () => {
    expect(validateKbFile(file("faq.pdf", 1024, "application/pdf"))).toBeNull();
  });
  it("rejects oversized uploads", () => {
    expect(validateKbFile(file("big.pdf", 21 * 1024 * 1024, "application/pdf"))).toMatch(/20 MB/);
  });
  it("rejects unlisted types", () => {
    expect(validateKbFile(file("photo.png", 1024, "image/png"))).toMatch(/accepted type/);
  });
});

describe("isKbUnavailable", () => {
  it("is true for 404s and false otherwise", () => {
    const notFound = new ApiError(404, "Not Found", null, "GET /api/v1/kb -> 404");
    const bad = new ApiError(422, "Unprocessable", null, "nope");
    expect(isKbUnavailable(notFound)).toBe(true);
    expect(isKbUnavailable(bad)).toBe(false);
    expect(isKbUnavailable(new Error("boom"))).toBe(false);
  });
});
