// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const RANGE = {
  preset: "custom",
  timezone: "Asia/Kolkata",
  start: "2026-11-30T18:30:00Z",
  end: "2026-12-14T18:30:00Z",
  prev_start: "2026-11-16T18:30:00Z",
  prev_end: "2026-11-30T18:30:00Z",
};

const SUMMARY = {
  range: RANGE,
  currency: "USD",
  total_spend: { value: "0", previous: 0, change_pct: 0 },
  total_requests: { value: 0, previous: 0, change_pct: 0 },
  total_tokens: { value: "0", previous: 0, change_pct: 0 },
  prompt_tokens: 0,
  completion_tokens: 0,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  reasoning_tokens: 0,
  active_models: 0,
  active_providers: 0,
  active_conversations: 0,
  avg_cost_per_request: "0",
  avg_tokens_per_request: 0,
  avg_response_ms: null,
  avg_ttfb_ms: null,
  streaming_sessions: 0,
  failed_requests: 0,
  estimated_requests: 0,
  projected_month_spend: "0",
  insights: [],
};

vi.mock("@/hooks/useAnalytics", () => ({
  useAnalyticsSummary: () => ({
    data: SUMMARY,
    isSuccess: true,
    isLoading: false,
    isError: false,
    isFetching: false,
    refetch: vi.fn(),
  }),
  useAnalyticsTimeseries: () => ({
    data: { range: RANGE, granularity: "day", points: [] },
    isFetching: false,
  }),
  useAnalyticsBreakdown: () => ({
    data: { range: RANGE, by_provider: [], by_model: [] },
    isFetching: false,
  }),
  useAnalyticsModels: () => ({ data: { range: RANGE, models: [] } }),
  useAnalyticsHeatmap: () => ({ data: { range: RANGE, cells: [] } }),
  useAnalyticsPerformance: () => ({
    data: {
      range: RANGE,
      avg_ttfb_ms: null,
      avg_completion_ms: null,
      avg_stream_duration_ms: null,
      avg_response_chars: null,
      avg_thinking_ms: null,
      avg_tool_calls_per_request: null,
      fastest_model: null,
      slowest_model: null,
      by_model: [],
      by_provider: [],
    },
    isFetching: false,
  }),
  useAnalyticsConversations: () => ({ data: { range: RANGE, most_active: [], most_expensive: [] } }),
  useAnalyticsRefresh: () => () => {},
  browserTimezone: () => "Asia/Kolkata",
}));

vi.mock("@/hooks/useConversationSearch", () => ({
  useAnalyticsWidgets: () => ({ data: undefined }),
}));

vi.mock("@/app/organizations/components/OrgAnalyticsDashboard", () => ({
  OrgAnalyticsDashboard: () => null,
}));

if (typeof Element.prototype.scrollIntoView !== "function") {
  Element.prototype.scrollIntoView = () => {};
}

import AnalyticsPage, { formatUtcRangeLabel } from "../page";
import { useOrgStore } from "@/store/org";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("analytics UTC range label (DEF-QA-11)", () => {
  it("formats the API range in UTC with an explicit UTC suffix", () => {
    expect(formatUtcRangeLabel(RANGE)).toBe("Nov 30 – Dec 14, 2026 · UTC");
  });

  it("renders the UTC range label in the analytics header", async () => {
    useOrgStore.setState({ context: { type: "personal" } });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => {
      root!.render(h(QueryClientProvider, { client: qc }, h(AnalyticsPage, null)));
    });
    await act(async () => {});

    const label = host.querySelector('[data-testid="range-resolved"]');
    expect(label).not.toBeNull();
    expect(label!.textContent).toBe("Nov 30 – Dec 14, 2026 · UTC");
    expect(host.querySelectorAll('[data-testid="range-resolved"]')).toHaveLength(1);
  });
});
