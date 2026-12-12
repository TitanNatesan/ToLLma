// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

import AnalyticsPage from "../page";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

if (typeof window.matchMedia !== "function") {
  window.matchMedia = (() => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
}

// jsdom has no ResizeObserver; charts (useElementSize) and the Radix popper
// only need observe/unobserve/disconnect to exist (no resize assertions here).
if (typeof window.ResizeObserver === "undefined") {
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

const RANGE = {
  preset: "this_month",
  timezone: "UTC",
  start: "2026-12-01",
  end: "2026-12-10",
  prev_start: "2026-11-01",
  prev_end: "2026-11-30",
};
const kv = (value: string | number) => ({ value, previous: 0, change_pct: 0 });

function summaryFixture(total: string) {
  return {
    range: RANGE,
    currency: "USD",
    total_spend: kv("1.00"),
    total_requests: kv(total),
    total_tokens: kv("100"),
    prompt_tokens: 60,
    completion_tokens: 40,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    reasoning_tokens: 0,
    active_models: 1,
    active_providers: 1,
    active_conversations: 1,
    avg_cost_per_request: "0.20",
    avg_tokens_per_request: 20,
    avg_response_ms: 100,
    avg_ttfb_ms: 50,
    streaming_sessions: 1,
    failed_requests: 0,
    estimated_requests: 0,
    projected_month_spend: "3.00",
    insights: [],
  };
}

const OK_BODIES: Record<string, unknown> = {
  summary: summaryFixture("5"),
  timeseries: { range: RANGE, granularity: "day", points: [] },
  breakdown: { range: RANGE, by_provider: [], by_model: [] },
  models: { range: RANGE, sort: "most_expensive", models: [] },
  heatmap: { range: RANGE, cells: [], max_requests: 0, peak: null, quiet: null, busiest_day: null },
  performance: {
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
  conversations: { range: RANGE, most_active: [], most_expensive: [] },
  widgets: {
    regeneration_count: 0,
    edit_count: 0,
    branch_count: 0,
    shared_conversations: 0,
    export_count: 0,
    most_regenerated: [],
    most_edited: [],
  },
};

function endpointOf(url: string): string {
  const path = new URL(url).pathname;
  return path.startsWith("/api/v1/analytics/") ? path.slice("/api/v1/analytics/".length) : `other:${path}`;
}

function mockAnalytics(
  overrides: Record<string, { status: number; body: unknown } | Promise<unknown>> = {},
) {
  const calls: string[] = [];
  const fetchMock = vi.fn(async (url: string) => {
    const endpoint = endpointOf(String(url));
    calls.push(endpoint);
    const override = overrides[endpoint];
    if (override instanceof Promise) return new Response(JSON.stringify(await override));
    if (override) return new Response(JSON.stringify(override.body), { status: override.status });
    return new Response(JSON.stringify((OK_BODIES as Record<string, unknown>)[endpoint] ?? {}));
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function counts(calls: string[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const c of calls) out[c] = (out[c] ?? 0) + 1;
  return out;
}

/** Radix DropdownMenuTrigger opens on pointerdown (button 0), not click. */
function openRadixMenu(trigger: HTMLElement) {
  act(() => {
    trigger.dispatchEvent(
      new PointerEvent("pointerdown", {
        bubbles: true,
        cancelable: true,
        button: 0,
        pointerId: 1,
        pointerType: "mouse",
      }),
    );
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

let root: Root | null = null;

async function renderAnalytics() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(QueryClientProvider, { client: qc }, h(AnalyticsPage, null)));
  });
  await act(async () => {});
  return host;
}

beforeEach(() => {
  window.location.hash = "";
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const SECONDARIES = ["models", "heatmap", "performance", "conversations", "widgets"];

describe("analytics query gating (FE-08)", () => {
  it("shows the custom prompt and fires nothing new while the range is incomplete", async () => {
    const calls = mockAnalytics();
    const host = await renderAnalytics();
    // Settle the default-range fan-out first so in-flight secondaries cannot
    // drift the snapshot while the picker interaction is in progress.
    await vi.waitFor(() => {
      for (const name of ["summary", "timeseries", "breakdown", ...SECONDARIES]) {
        expect(counts(calls)[name]).toBe(1);
      }
    });
    const before = calls.length;
    openRadixMenu(host.querySelector('[data-testid="range-picker"]') as HTMLElement);
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-testid="range-custom"]')).not.toBeNull();
    });
    act(() => {
      (document.body.querySelector('[data-testid="range-custom"]') as HTMLElement).click();
    });
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="analytics-custom-prompt"]')).not.toBeNull();
    });
    await act(async () => {});
    // Custom without both dates disables every query: entering the state
    // must not fire anything beyond the initial mount fetches.
    expect(calls).toHaveLength(before);
    expect(host.querySelector('[data-testid="range-start"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="range-end"]')).not.toBeNull();
  });

  it("keeps secondary queries silent when the summary errors", async () => {
    const calls = mockAnalytics({ summary: { status: 500, body: { detail: "x" } } });
    const host = await renderAnalytics();
    await vi.waitFor(() => expect(host.textContent).toContain("Analytics unavailable"));
    expect(counts(calls).summary).toBeGreaterThanOrEqual(1);
    for (const name of SECONDARIES) {
      expect(counts(calls)[name] ?? 0).toBe(0);
    }
    expect(host.querySelector('[data-testid="analytics-section-models"]')).toBeNull();
  });

  it("renders the empty state and fires no secondary queries on zero traffic", async () => {
    const calls = mockAnalytics({ summary: { status: 200, body: summaryFixture("0") } });
    const host = await renderAnalytics();
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="analytics-empty"]')).not.toBeNull();
    });
    expect(host.querySelector('[data-testid="analytics-section-models"]')).toBeNull();
    // Empty success must stay silent at the fetch level too: the gate is
    // documented as error/empty ranges never fanning out (page.tsx:219-222),
    // so no secondary query may fire for a zero-traffic range.
    for (const name of SECONDARIES) {
      expect(counts(calls)[name] ?? 0).toBe(0);
    }
  });

  it("fires each query once on success and refetches only models on sort change", async () => {
    const calls = mockAnalytics();
    const host = await renderAnalytics();
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="analytics-section-models"]')).not.toBeNull();
    });
    await vi.waitFor(() => {
      for (const name of ["summary", "timeseries", "breakdown", ...SECONDARIES]) {
        expect(counts(calls)[name]).toBe(1);
      }
    });
    act(() => {
      (host.querySelector('[data-testid="model-sort"]') as HTMLElement).click();
    });
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-testid="model-sort-option-most_used"]')).not.toBeNull();
    });
    act(() => {
      (document.body.querySelector('[data-testid="model-sort-option-most_used"]') as HTMLElement).click();
    });
    await vi.waitFor(() => expect(counts(calls).models).toBe(2));
    for (const name of ["summary", "timeseries", "breakdown", "heatmap", "performance", "conversations", "widgets"]) {
      expect(counts(calls)[name]).toBe(1);
    }
  });

  it("shows deferred skeletons until each query resolves", async () => {
    const summaryGate = deferred<unknown>();
    const modelsGate = deferred<unknown>();
    const calls = mockAnalytics({ summary: summaryGate.promise, models: modelsGate.promise });
    const host = await renderAnalytics();
    await vi.waitFor(() => expect(host.textContent).toContain("Crunching your usage data"));
    expect(host.querySelector('[data-testid="analytics-section-models"]')).toBeNull();
    await act(async () => {
      summaryGate.resolve(summaryFixture("5"));
    });
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="analytics-section-models"]')).not.toBeNull();
    });
    // Summary resolved but models still pending: the section skeleton shows.
    expect(host.querySelector('[data-testid="analytics-section-models"]')!.textContent).toContain("Loading");
    await vi.waitFor(() => expect(counts(calls).models).toBe(1));
    await act(async () => {
      modelsGate.resolve(OK_BODIES.models);
    });
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="analytics-section-models"]')!.textContent).not.toContain("Loading");
    });
  });
});
