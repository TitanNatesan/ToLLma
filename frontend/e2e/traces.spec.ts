// Traces explorer against REAL backend shapes (TraceList {items} of
// TraceRead, TraceDetail {trace, spans: SpanNode[], span_count}).
// Span tree arrives nested; refs only, never bodies.
// Calls are intercepted; only auth is real.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs, mockAuthUser } from "./helpers";

const TRACE1 = {
  trace_id: "trace-1",
  scope_type: "user",
  scope_id: "user-1",
  root_kind: "agent_run",
  status: "ok",
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:05Z",
};

const TRACE2 = {
  trace_id: "trace-2",
  scope_type: "user",
  scope_id: "user-1",
  root_kind: "gateway",
  status: "error",
  started_at: "2026-01-02T00:00:00Z",
  finished_at: null,
};

async function mockTraces(page: Page) {
  for (const pattern of ["**/api/v1/traces", "**/api/v1/traces?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [TRACE1, TRACE2] }) }),
    );
  }
  await page.route("**/api/v1/traces/trace-1?*", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        trace: TRACE1,
        span_count: 3,
        spans: [
          {
            span: {
              span_id: "span-root",
              trace_id: "trace-1",
              name: "agent run",
              kind: "run",
              status: "ok",
              latency_ms: 5000,
              total_tokens: 1200,
              total_cost: 0.0024,
              prompt_log_id: null,
              session_key: "sess-1",
              error_code: null,
              started_at: "2026-01-01T00:00:00Z",
            },
            children: [
              {
                span: {
                  span_id: "span-step",
                  trace_id: "trace-1",
                  parent_span_id: "span-root",
                  name: "tool call",
                  kind: "tool",
                  status: "ok",
                  latency_ms: 800,
                  total_tokens: 300,
                  total_cost: 0.0006,
                  prompt_log_id: "plog-1",
                  session_key: null,
                  error_code: null,
                  started_at: "2026-01-01T00:00:01Z",
                },
                children: [],
              },
            ],
          },
          {
            span: {
              span_id: "span-orphan",
              trace_id: "trace-1",
              name: "orphan",
              kind: "llm",
              status: "error",
              latency_ms: 100,
              error_code: "timeout",
              started_at: "2026-01-01T00:00:02Z",
            },
            children: [],
          },
        ],
      }),
    }),
  );
}

test("traces list renders root kinds and opens detail", async ({ page }) => {
  await apiLoginAs(page, "tr");
  await mockAuthUser(page);
  await mockTraces(page);

  await page.goto("/traces");
  await expect(page.getByTestId("traces-page")).toBeVisible();
  await expect(page.getByTestId("trace-row-trace-1")).toContainText("trace-1".slice(0, 8));
  await expect(page.getByTestId("trace-row-trace-1")).toContainText("agent_run");

  await page.getByTestId("trace-row-trace-1").click();
  // Detail route chunk can load slowly under host load; same assertion, more headroom.
  await expect(page.getByTestId("trace-detail-page")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("trace-summary")).toContainText("3 spans");

  // Nested span tree: parent, indented child with refs, orphan with error.
  await expect(page.getByTestId("span-span-root")).toContainText("agent run");
  await expect(page.getByTestId("span-span-root")).toContainText("1,200 tok");
  await expect(page.getByTestId("span-span-step")).toContainText("tool call");
  await expect(page.getByTestId("span-span-step")).toContainText("plog-1".slice(0, 8));
  await expect(page.getByTestId("span-span-orphan")).toContainText("timeout");
});

test("traces detail shows honest empty state for unknown trace", async ({ page }) => {
  await apiLoginAs(page, "tr-404");
  await mockAuthUser(page);
  for (const pattern of ["**/api/v1/traces", "**/api/v1/traces?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [TRACE1] }) }),
    );
  }
  await page.route("**/api/v1/traces/trace-1?*", async (route) =>
    route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "nope" }) }),
  );

  await page.goto("/traces");
  await page.getByTestId("trace-row-trace-1").click();
  await expect(page.getByTestId("trace-unavailable")).toContainText("Trace not found");
});

test("traces list shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "tr-noroutes");
  await mockAuthUser(page);
  for (const pattern of ["**/api/v1/traces", "**/api/v1/traces?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "nope" }) }),
    );
  }
  await page.goto("/traces");
  await expect(page.getByTestId("traces-unavailable")).toContainText("aren't available yet");
});

test("traces pages stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "tr-m");
  await mockAuthUser(page);
  await mockTraces(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/traces");
  await expect(page.getByTestId("traces-page")).toBeVisible();
  await expect(page.getByTestId("trace-row-trace-1")).toBeVisible();

  await page.getByTestId("trace-row-trace-1").click();
  await expect(page.getByTestId("trace-detail-page")).toBeVisible();
  await expect(page.getByTestId("trace-spans")).toBeVisible();
});
