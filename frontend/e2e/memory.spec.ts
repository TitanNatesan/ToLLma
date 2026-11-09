// Memory UI against REAL backend shapes (MemoryRead bare-array list,
// RecallPreviewOut {hits}, tombstone delete, correction mints a new row).
// Calls are intercepted; only auth is real.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs, mockAuthUser } from "./helpers";

const FACTS = [
  {
    id: "f-1",
    scope_type: "user",
    scope_id: "11111111-1111-1111-1111-111111111111",
    agent_id: null,
    content: "The user prefers concise summaries.",
    importance: 0.8,
    expires_at: null,
    provenance: {},
    supersedes_id: null,
    status: "active",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
  },
  {
    id: "f-2",
    scope_type: "user",
    scope_id: "11111111-1111-1111-1111-111111111111",
    agent_id: null,
    content: "Old preference (superseded).",
    importance: 0.3,
    expires_at: "2027-01-01T00:00:00Z",
    provenance: {},
    supersedes_id: null,
    status: "active",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
  },
];

async function mockMemory(page: Page) {
  for (const pattern of ["**/api/v1/memory", "**/api/v1/memory?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { content: string; importance?: number };
        return route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify({
            ...FACTS[0],
            id: "f-new",
            content: body.content,
            importance: body.importance ?? 0.5,
          }),
        });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(FACTS) });
    });
  }
  await page.route("**/api/v1/memory/f-1/correct", async (route) =>
    route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        ...FACTS[0],
        id: "f-3",
        content: "The user prefers detailed summaries.",
        supersedes_id: "f-1",
      }),
    }),
  );
  await page.route("**/api/v1/memory/f-2", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "deleted" }) }),
  );
  await page.route("**/api/v1/memory/recall-preview", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        hits: [{ fact_id: "f-1", score: 0.91, content: FACTS[0].content, importance: 0.8 }],
      }),
    }),
  );
}

test("memory list renders facts and creates", async ({ page }) => {
  await apiLoginAs(page, "mem");
  await mockAuthUser(page);
  await mockMemory(page);

  await page.goto("/memory");
  await expect(page.getByTestId("memory-page")).toBeVisible();
  await expect(page.getByTestId("memory-row-f-1")).toContainText("concise summaries");
  await expect(page.getByTestId("memory-row-f-2")).toContainText("2027");

  await page.getByTestId("memory-new").click();
  await page.getByTestId("memory-content").fill("The user likes dark mode.");
  await page.getByTestId("memory-create-submit").click();
  await expect(page.getByTestId("memory-create-dialog")).toHaveCount(0);
});

test("memory correct mints a new version and delete tombstones", async ({ page }) => {
  await apiLoginAs(page, "mem-cd");
  await mockAuthUser(page);
  await mockMemory(page);

  await page.goto("/memory");
  await expect(page.getByTestId("memory-row-f-1")).toBeVisible();

  await page.getByTestId("memory-correct-f-1").click();
  await page.getByTestId("memory-correct-content").fill("The user prefers detailed summaries.");
  await page.getByTestId("memory-correct-submit").click();
  await expect(page.getByTestId("memory-correct-dialog")).toHaveCount(0);

  await page.getByTestId("memory-delete-f-2").click();
  await expect(page.getByText("Delete this fact?")).toBeVisible();
});

test("memory recall preview shows hits with scores", async ({ page }) => {
  await apiLoginAs(page, "mem-recall");
  await mockAuthUser(page);
  await mockMemory(page);

  await page.goto("/memory");
  await expect(page.getByTestId("memory-page")).toBeVisible();
  await page.getByTestId("recall-query").fill("summary preference");
  await page.getByTestId("recall-run").click();
  await expect(page.getByTestId("recall-hit-f-1")).toContainText("concise summaries");
  await expect(page.getByTestId("recall-hit-f-1")).toContainText("0.910");
});

test("memory stays usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "mem-m");
  await mockAuthUser(page);
  await mockMemory(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/memory");
  await expect(page.getByTestId("memory-page")).toBeVisible();
  await expect(page.getByTestId("memory-row-f-1")).toBeVisible();
  await expect(page.getByTestId("recall-preview")).toBeVisible();
});

test("memory shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "mem-404");
  await mockAuthUser(page);
  for (const pattern of ["**/api/v1/memory", "**/api/v1/memory?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "nope" }) }),
    );
  }
  await page.goto("/memory");
  await expect(page.getByTestId("memory-unavailable")).toContainText("isn't available yet");
});
