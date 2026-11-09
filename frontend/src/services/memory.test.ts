import { describe, expect, it } from "vitest";
import {
  isMemoryUnavailable,
  normalizeFact,
  normalizeRecallHits,
} from "./memory";
import { ApiError } from "./api";

describe("normalizeFact", () => {
  it("normalizes a canonical fact row", () => {
    const fact = normalizeFact({
      id: "f-1",
      scope_type: "user",
      scope_id: "u-1",
      content: "prefers concise",
      importance: 0.8,
      expires_at: null,
      status: "active",
      supersedes_id: null,
      agent_id: null,
      provenance: { source: "chat" },
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
    });
    expect(fact).toMatchObject({ id: "f-1", content: "prefers concise", importance: 0.8, status: "active" });
  });

  it("returns null when the row has no id, never throws on junk", () => {
    expect(normalizeFact({})).toBeNull();
    expect(normalizeFact(null)).toBeNull();
    expect(normalizeFact("junk")).toBeNull();
    expect(normalizeFact({ id: "f-1", importance: "high", provenance: [1] })).toMatchObject({
      importance: null,
      provenance: null,
    });
  });
});

describe("normalizeRecallHits", () => {
  it("accepts the {hits} envelope and bare arrays", () => {
    const hit = { fact_id: "f-1", score: 0.91, content: "x", importance: 0.5 };
    expect(normalizeRecallHits({ hits: [hit] })).toHaveLength(1);
    expect(normalizeRecallHits([hit])).toHaveLength(1);
    expect(normalizeRecallHits({ hits: [{ nope: 1 }] })).toHaveLength(0);
    expect(normalizeRecallHits(null)).toEqual([]);
  });
});

describe("isMemoryUnavailable", () => {
  it("is true for 404s only", () => {
    expect(isMemoryUnavailable(new ApiError(404, "x", null, "m"))).toBe(true);
    expect(isMemoryUnavailable(new ApiError(403, "x", null, "m"))).toBe(false);
    expect(isMemoryUnavailable(new Error("boom"))).toBe(false);
  });
});
