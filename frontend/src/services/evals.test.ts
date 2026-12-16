import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getEvalDataset,
  getEvalRun,
  isEvalRunTerminal,
  listEvalDatasets,
  isEvalUnavailable,
  normalizeCaseResult,
  normalizeDataset,
  normalizeFailureAnalysis,
  normalizeItem,
  normalizeRun,
  normalizeRunComparison,
  normalizeRunResults,
  parseBulkItems,
  parseExpected,
} from "./evals";
import { ApiError } from "./api";

describe("normalizeDataset", () => {
  it("normalizes a canonical dataset row", () => {
    expect(
      normalizeDataset({ id: "d-1", name: "regs", owner_org_id: null, item_count: 3, created_at: "2026-01-01", updated_at: "2026-01-02" }),
    ).toMatchObject({ id: "d-1", name: "regs", item_count: 3 });
  });

  it("returns null on unreadable rows, never throws", () => {
    expect(normalizeDataset({})).toBeNull();
    expect(normalizeDataset(null)).toBeNull();
  });
});

describe("normalizeItem", () => {
  it("keeps object expected, nulls strings/arrays (live EvalItemRead)", () => {
    expect(normalizeItem({ id: "i-1", input_ref: "in", expected: { a: 1 } }, "d-1")).toMatchObject({
      expected: { a: 1 },
      dataset_id: "d-1",
    });
    expect(normalizeItem({ id: "i-1", input_ref: "in", expected: "out" })?.expected).toBeNull();
  });
});

describe("normalizeRun", () => {
  it("accepts run_id or id, tolerates missing aggregate (queued)", () => {
    const run = normalizeRun({ run_id: "r-1", dataset_id: "d-1", target_type: "prompt_version", target_id: "v-1", status: "queued" }, "d-1");
    expect(run).toMatchObject({ id: "r-1", status: "queued", aggregate: null });
    const done = normalizeRun({ id: "r-2", status: "succeeded", aggregate: { pass_rate: 0.9, avg_score: 0.8, n: 10 } });
    expect(done?.aggregate).toMatchObject({ pass_rate: 0.9, n: 10 });
  });
});

describe("parseExpected", () => {
  it("accepts a JSON object, rejects blanks/scalars/arrays", () => {
    expect(parseExpected('{"answer": "42"}')).toEqual({ expected: { answer: "42" }, error: null });
    expect(parseExpected("  ").error).toBe("Expected is required.");
    expect(parseExpected("42").error).toBe("Expected must be a JSON object.");
    expect(parseExpected("[1]").error).toBe("Expected must be a JSON object.");
    expect(parseExpected("{oops").error).toBe("Expected must be valid JSON.");
  });
});

describe("normalizeCaseResult", () => {
  it("normalizes a case row, null when passed is missing", () => {
    expect(
      normalizeCaseResult({ item_id: "i-1", passed: false, score: 0.2, error_code: "timeout", trace_id: "t-1" }),
    ).toMatchObject({ item_id: "i-1", passed: false, error_code: "timeout" });
    expect(normalizeCaseResult({ score: 1 })).toBeNull();
  });
});

describe("normalizeRunResults", () => {
  it("accepts the ResultList envelope, drops unreadable rows", () => {
    const results = normalizeRunResults({
      run_id: "r-1",
      items: [{ item_id: "i-1", passed: true, score: 1 }, { nope: 1 }],
      aggregate: { pass_rate: 1, avg_score: 1, n: 1 },
    });
    expect(results?.items).toHaveLength(1);
    expect(results?.aggregate).toMatchObject({ n: 1 });
    expect(normalizeRunResults({})).toBeNull();
  });
});

describe("normalizeFailureAnalysis", () => {
  it("captures by_code histogram and examples, null without run_id", () => {
    const analysis = normalizeFailureAnalysis({
      run_id: "r-1",
      total: 2,
      by_code: { timeout: 2, other: "x" },
      examples: { timeout: ["item-a", null, 5] },
    });
    expect(analysis).toMatchObject({ total: 2, by_code: { timeout: 2 } });
    expect(analysis?.examples.timeout).toEqual(["item-a", null]);
    expect(normalizeFailureAnalysis({})).toBeNull();
  });
});

describe("normalizeRunComparison", () => {
  it("captures deltas and verdict, null without both ids", () => {
    expect(
      normalizeRunComparison({ base_run_id: "b", candidate_run_id: "c", delta_pass_rate: 0.1, delta_avg_score: -0.02, verdict: "regression" }),
    ).toMatchObject({ verdict: "regression", delta_pass_rate: 0.1 });
    expect(normalizeRunComparison({ base_run_id: "b" })).toBeNull();
  });
});

describe("parseBulkItems", () => {
  it("accepts a JSON array of input_ref/expected objects", () => {
    const { items, error } = parseBulkItems('[{"input_ref": "a", "expected": {"answer": "b"}}]');
    expect(error).toBeNull();
    expect(items).toEqual([{ input_ref: "a", expected: { answer: "b" } }]);
  });

  it("rejects blank input, non-arrays, oversize batches, and missing input_ref", () => {
    expect(parseBulkItems("  ").error).toBeTruthy();
    expect(parseBulkItems("{}").error).toBe("Must be a JSON array.");
    expect(parseBulkItems("{oops").error).toBe("Must be valid JSON.");
    expect(parseBulkItems(JSON.stringify(new Array(501).fill({ input_ref: "a", expected: "" }))).error).toContain("500");
    expect(parseBulkItems('[{"expected": "b"}]').error).toContain("input_ref");
    expect(parseBulkItems('[{"input_ref": "a", "expected": "b"}]').error).toContain("JSON object");
  });
});

describe("isEvalRunTerminal", () => {
  it("stops polling on succeeded/failed/partial only", () => {
    expect(isEvalRunTerminal("succeeded")).toBe(true);
    expect(isEvalRunTerminal("failed")).toBe(true);
    expect(isEvalRunTerminal("partial")).toBe(true); // Phase 1: partial is terminal
    expect(isEvalRunTerminal("queued")).toBe(false);
    expect(isEvalRunTerminal("running")).toBe(false);
    expect(isEvalRunTerminal(undefined)).toBe(false);
  });
});

describe("isEvalUnavailable", () => {
  it("is true for 404s only", () => {
    expect(isEvalUnavailable(new ApiError(404, "x", null, "m"))).toBe(true);
    expect(isEvalUnavailable(new ApiError(500, "x", null, "m"))).toBe(false);
  });
});

describe("eval service org scoping (Phase 1)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.NEXT_PUBLIC_API_URL;
    delete process.env.BACKEND_URL;
  });

  function stubFetch() {
    const fetchMock = vi.fn(async (url: string) => {
      const u = String(url);
      if (u.includes("/datasets/d-1") && !u.includes("/runs")) {
        return new Response(JSON.stringify({ id: "d-1", name: "x", owner_org_id: "org-1", item_count: 0 }));
      }
      if (u.includes("/runs/r-1")) {
        return new Response(JSON.stringify({ run_id: "r-1", dataset_id: "d-1", status: "succeeded" }));
      }
      return new Response(JSON.stringify([]));
    });
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    return fetchMock;
  }

  it("sends org_id on dataset/run reads", async () => {
    const fetchMock = stubFetch();
    await listEvalDatasets({ org_id: "org-1" });
    await getEvalDataset("d-1", "org-1");
    await getEvalRun("r-1", "org-1");
    const urls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(urls).toHaveLength(3);
    for (const u of urls) expect(u).toContain("org_id=org-1");
  });

  it("omits org_id for personal scope", async () => {
    const fetchMock = stubFetch();
    await getEvalRun("r-1");
    expect(String(fetchMock.mock.calls[0]?.[0])).not.toContain("org_id=");
  });
});

describe("EVAL_KEYS org scoping (Phase 1)", () => {
  it("query keys carry the org scope so caches never bleed across orgs", async () => {
    const { EVAL_KEYS } = await import("@/hooks/useEvals");
    expect(EVAL_KEYS.datasets("org-1")).toEqual(["evals", "datasets", "org-1"]);
    expect(EVAL_KEYS.datasets(null)).toEqual(["evals", "datasets", null]);
    expect(EVAL_KEYS.run("r-1", "org-1")).not.toEqual(EVAL_KEYS.run("r-1", null));
    expect(EVAL_KEYS.dataset("d-1", "org-1")).toEqual(["evals", "dataset", "org-1", "d-1"]);
  });
});
