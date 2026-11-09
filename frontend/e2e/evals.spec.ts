// Evals UI against REAL backend shapes (DatasetList/RunList {items},
// EvalItemRead with object expected, ResultList, FailureAnalysisRead,
// ComparisonRead). Calls are intercepted; only auth is real.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs, mockAuthUser } from "./helpers";

const DS1 = {
  id: "ds-1",
  name: "support-regressions",
  owner_user_id: "user-1",
  owner_org_id: null,
  item_count: 2,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const ITEMS = [
  { id: "it-1", dataset_id: "ds-1", input_ref: "prompt-1", expected: { answer: "42" }, created_at: "2026-01-01T00:00:00Z" },
  { id: "it-2", dataset_id: "ds-1", input_ref: "prompt-2", expected: { answer: "no" }, created_at: "2026-01-01T00:00:00Z" },
];

const RUN1 = {
  id: "run-1",
  dataset_id: "ds-1",
  target_type: "prompt_version",
  target_id: "pv-1",
  status: "succeeded",
  aggregate: { pass_rate: 0.5, avg_score: 0.6, n: 2 },
  created_at: "2026-01-03T00:00:00Z",
  updated_at: "2026-01-03T00:01:00Z",
};

const RUN2 = {
  id: "run-2",
  dataset_id: "ds-1",
  target_type: "prompt_version",
  target_id: "pv-2",
  status: "succeeded",
  aggregate: { pass_rate: 1.0, avg_score: 0.95, n: 2 },
  created_at: "2026-01-04T00:00:00Z",
  updated_at: "2026-01-04T00:01:00Z",
};

async function mockEvals(page: Page) {
  for (const pattern of ["**/api/v1/evals/datasets", "**/api/v1/evals/datasets?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...DS1, id: "ds-new", name: body.name, item_count: 0 }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [DS1] }) });
    });
  }
  await page.route("**/api/v1/evals/datasets/ds-1", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(DS1) }),
  );
  for (const pattern of ["**/api/v1/evals/datasets/ds-1/items", "**/api/v1/evals/datasets/ds-1/items?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { input_ref?: string; items?: { input_ref: string; expected: object }[] };
        if (Array.isArray(body.items)) {
          return route.fulfill({
            status: 201,
            contentType: "application/json",
            body: JSON.stringify(body.items.map((it, i) => ({ id: `it-new-${i}`, dataset_id: "ds-1", input_ref: it.input_ref, expected: it.expected, created_at: "2026-01-05T00:00:00Z" }))),
          });
        }
        return route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify({ id: "it-new", dataset_id: "ds-1", input_ref: body.input_ref, expected: { answer: "x" }, created_at: "2026-01-05T00:00:00Z" }),
        });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: ITEMS }) });
    });
  }
  for (const pattern of ["**/api/v1/evals/datasets/ds-1/runs", "**/api/v1/evals/datasets/ds-1/runs?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        return route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ ...RUN1, id: "run-new", status: "queued", aggregate: null }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [RUN1, RUN2] }) });
    });
  }
  await page.route("**/api/v1/evals/runs/run-1", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(RUN1) }),
  );
  await page.route("**/api/v1/evals/runs/run-1/results", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        run_id: "run-1",
        items: [
          { item_id: "it-1", passed: true, score: 1.0, error_code: null, latency_ms: 120, trace_id: "trace-aaa" },
          { item_id: "it-2", passed: false, score: 0.2, error_code: "timeout", latency_ms: 5000, trace_id: null },
        ],
        aggregate: { pass_rate: 0.5, avg_score: 0.6, n: 2 },
      }),
    }),
  );
  await page.route("**/api/v1/evals/runs/run-1/failures", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        run_id: "run-1",
        total: 1,
        by_code: { timeout: 1 },
        examples: { timeout: ["prompt-2"] },
      }),
    }),
  );
  await page.route("**/api/v1/evals/runs/compare?*", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        base_run_id: "run-1",
        candidate_run_id: "run-2",
        delta_pass_rate: 0.5,
        delta_avg_score: 0.35,
        verdict: "improvement",
        flips: [{ item_id: "it-2" }],
        n_flips: 1,
      }),
    }),
  );
}

test("evals list renders and creates", async ({ page }) => {
  await apiLoginAs(page, "ev");
  await mockAuthUser(page);
  await mockEvals(page);

  await page.goto("/evals");
  await expect(page.getByTestId("evals-page")).toBeVisible();
  await expect(page.getByTestId("eval-row-ds-1")).toContainText("support-regressions");

  await page.getByTestId("eval-new").click();
  await page.getByTestId("eval-name").fill("new-mocked");
  await page.getByTestId("eval-create-submit").click();
  await expect(page.getByTestId("eval-create-dialog")).toHaveCount(0);
});

test("evals detail shows items, runs, results, and failures", async ({ page }) => {
  await apiLoginAs(page, "ev-detail");
  await mockAuthUser(page);
  await mockEvals(page);

  await page.goto("/evals/ds-1");
  await expect(page.getByTestId("eval-detail-page")).toBeVisible();
  await expect(page.getByText("support-regressions")).toBeVisible();

  // Items carry object expectations, rendered as JSON.
  await expect(page.getByTestId("eval-item-it-1")).toContainText("prompt-1");
  await expect(page.getByTestId("eval-item-it-1")).toContainText('"answer"');

  // Runs: first run auto-selected, aggregate badges.
  await expect(page.getByTestId("eval-run-run-1")).toContainText("succeeded");
  await expect(page.getByTestId("eval-aggregate")).toContainText("50.0%");

  // Per-item results with pass/fail verdicts and trace refs.
  await expect(page.getByTestId("eval-case-it-2")).toContainText("fail");
  await expect(page.getByTestId("eval-case-it-1")).toContainText("trace");

  // Failure analysis: error-code histogram + examples.
  await expect(page.getByTestId("eval-failure-codes")).toContainText("timeout: 1");
  await expect(page.getByTestId("eval-failure-example-timeout-0")).toContainText("prompt-2");
});

test("evals detail adds items and queues runs", async ({ page }) => {
  await apiLoginAs(page, "ev-mut");
  await mockAuthUser(page);
  await mockEvals(page);

  await page.goto("/evals/ds-1");
  await expect(page.getByTestId("eval-detail-page")).toBeVisible();

  await page.getByTestId("eval-item-open").click();
  await page.getByTestId("eval-input-ref").fill("prompt-3");
  await page.getByTestId("eval-expected").fill('{"answer": "yes"}');
  await page.getByTestId("eval-item-submit").click();
  await expect(page.getByTestId("eval-item-dialog")).toHaveCount(0);

  await page.getByTestId("eval-bulk-open").click();
  await page.getByTestId("eval-bulk-json").fill('[{"input_ref": "prompt-4", "expected": {"answer": "maybe"}}]');
  await page.getByTestId("eval-bulk-submit").click();
  await expect(page.getByTestId("eval-bulk-dialog")).toHaveCount(0);

  await page.getByTestId("eval-run-open").click();
  await page.getByTestId("eval-target-id").fill("pv-3");
  await page.getByTestId("eval-run-submit").click();
  await expect(page.getByTestId("eval-run-dialog")).toHaveCount(0);
});

test("evals compare shows deltas and verdict", async ({ page }) => {
  await apiLoginAs(page, "ev-compare");
  await mockAuthUser(page);
  await mockEvals(page);

  await page.goto("/evals/ds-1");
  await expect(page.getByTestId("eval-detail-page")).toBeVisible();
  await page.getByTestId("eval-compare-open").click();
  await expect(page.getByTestId("eval-compare-result")).toContainText("improvement");
  await expect(page.getByTestId("eval-compare-result")).toContainText("50.0");
});

test("evals pages stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "ev-m");
  await mockAuthUser(page);
  await mockEvals(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/evals");
  await expect(page.getByTestId("evals-page")).toBeVisible();
  await expect(page.getByTestId("eval-row-ds-1")).toBeVisible();

  await page.goto("/evals/ds-1");
  await expect(page.getByTestId("eval-detail-page")).toBeVisible();
  await expect(page.getByTestId("eval-items-card")).toBeVisible();
  await expect(page.getByTestId("eval-runs-card")).toBeVisible();
  await expect(page.getByTestId("eval-result-card")).toBeVisible();
});

test("evals list shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "ev-404");
  await mockAuthUser(page);
  for (const pattern of ["**/api/v1/evals/datasets", "**/api/v1/evals/datasets?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "nope" }) }),
    );
  }
  await page.goto("/evals");
  await expect(page.getByTestId("evals-unavailable")).toContainText("aren't available yet");
});
