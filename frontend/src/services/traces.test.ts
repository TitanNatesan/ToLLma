import { describe, expect, it } from "vitest";
import {
  buildSpanTree,
  flattenSpanNodes,
  isTraceUnavailable,
  normalizeSpan,
  normalizeTrace,
  normalizeTraceDetail,
} from "./traces";
import { ApiError } from "./api";

describe("normalizeTrace", () => {
  it("normalizes a live TraceRead row (refs + root kind, no bodies)", () => {
    expect(
      normalizeTrace({ trace_id: "t-1", scope_type: "org", scope_id: "o-1", root_kind: "run", status: "ok", started_at: "2026-01-01" }),
    ).toMatchObject({ trace_id: "t-1", root_kind: "run", status: "ok" });
  });

  it("accepts id alias, null on junk", () => {
    expect(normalizeTrace({ id: "t-2" })?.trace_id).toBe("t-2");
    expect(normalizeTrace({})).toBeNull();
    expect(normalizeTrace(null)).toBeNull();
  });
});

describe("normalizeSpan", () => {
  it("keeps refs, drops nothing readable, null on junk", () => {
    const span = normalizeSpan({
      span_id: "s-1",
      trace_id: "t-1",
      parent_span_id: null,
      name: "gateway",
      kind: "run",
      status: "ok",
      latency_ms: 300,
      total_tokens: 100,
      total_cost: 0.001,
      prompt_log_id: "p-1",
      session_key: "sess",
      error_code: null,
      started_at: "2026-01-01",
    });
    expect(span).toMatchObject({ span_id: "s-1", prompt_log_id: "p-1", session_key: "sess" });
    expect(normalizeSpan({})).toBeNull();
  });
});

describe("normalizeTraceDetail", () => {
  it("unwraps the live SpanNode tree with parent links", () => {
    const detail = normalizeTraceDetail({
      trace: { trace_id: "t-1" },
      span_count: 2,
      spans: [
        { span: { span_id: "root", name: "run" }, children: [{ span: { span_id: "child", name: "step" }, children: [] }] },
      ],
    });
    expect(detail?.trace.trace_id).toBe("t-1");
    expect(detail?.span_count).toBe(2);
    expect(detail?.spans.map((s) => [s.span_id, s.parent_span_id])).toEqual([
      ["root", null],
      ["child", "root"],
    ]);
    expect(normalizeTraceDetail({})).toBeNull();
  });
});

describe("flattenSpanNodes", () => {
  it("accepts already-flat span arrays with explicit parents", () => {
    const spans = flattenSpanNodes(
      [
        { span_id: "a", name: "a" },
        { span_id: "b", name: "b", parent_span_id: "a" },
      ],
      "t-1",
    );
    expect(spans.map((s) => [s.span_id, s.parent_span_id])).toEqual([
      ["a", null],
      ["b", "a"],
    ]);
    expect(flattenSpanNodes(null)).toEqual([]);
  });
});

describe("buildSpanTree", () => {
  const span = (span_id: string, parent_span_id: string | null, started_at: string) => ({
    span_id, trace_id: "t", parent_span_id, name: span_id, kind: "", status: "",
    latency_ms: null, total_tokens: null, total_cost: null, prompt_log_id: null,
    session_key: null, error_code: null, started_at, finished_at: null,
  });

  it("nests children, keeps orphans and self-cycles as roots", () => {
    const roots = buildSpanTree([
      span("child", "root", "2026-01-01T00:00:01Z"),
      span("root", null, "2026-01-01T00:00:00Z"),
      span("orphan", "missing", "2026-01-01T00:00:02Z"),
      span("loop", "loop", "2026-01-01T00:00:03Z"),
    ]);
    const ids = roots.map((r) => r.span.span_id);
    expect(ids).toContain("root");
    expect(ids).toContain("orphan");
    expect(ids).toContain("loop");
    const root = roots.find((r) => r.span.span_id === "root")!;
    expect(root.children.map((c) => c.span.span_id)).toEqual(["child"]);
    expect(root.children[0].depth).toBe(1);
  });
});

describe("isTraceUnavailable", () => {
  it("is true for 404s only", () => {
    expect(isTraceUnavailable(new ApiError(404, "x", null, "m"))).toBe(true);
    expect(isTraceUnavailable(new ApiError(403, "x", null, "m"))).toBe(false);
  });
});
