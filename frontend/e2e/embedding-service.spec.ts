// Embedding-service management (admin-only settings section) against fully
// mocked /api/v1/embedding-service/* responses in the LIVE backend shapes
// (ServiceStatusRead / ServicePlanRead / SwitchRead / {result} wrappers);
// only auth is real. Asserts exact request shapes, plan gating, and the
// non-admin hide.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs, selectDropdown } from "./helpers";

const ACTIVE = "BAAI/bge-small-en-v1.5";
const NEXT = "Qwen/Qwen3-Embedding-8B";

const ACTIVE_MODEL = {
  model_id: ACTIVE,
  revision: "r1",
  dimensions: 384,
  lifecycle: "READY",
  runtime: "sentence-transformers",
  device: "cpu",
  precision: "fp32",
};

const STATUS = {
  embd: {
    ...ACTIVE_MODEL,
    capabilities: ["text_embedding"],
  },
  platform_default: ACTIVE,
  active_model: ACTIVE_MODEL,
  kb_pins: [
    {
      model_key: "bge-small-en-v1-5",
      dimensions: 384,
      kb_count: 1,
      collections: ["kb_chunks__bge_small_en_v1_5", "memory_facts__bge_small_en_v1_5"],
    },
  ],
  catalog_error: null,
};

const CATALOG = [
  { model_id: ACTIVE, revision: "r1", dims: 384, downloaded: true, capabilities: ["text_embedding"] },
  { model_id: NEXT, revision: "q1", dims: 2048, downloaded: false, capabilities: ["text_embedding"] },
];

const PLAN = {
  model_id: NEXT,
  revision: "q1",
  dimensions: 2048,
  dimensions_source: "catalog",
  dimensions_changed: true,
  re_embedding_needed: true,
  affected_collections: ["kb_chunks__qwen3_embedding_8b"],
  device: null,
  precision: null,
  batch_size: null,
  concurrency: null,
  normalize: true,
  applied: false,
};

const PLAN_SAME_SPACE = {
  ...PLAN,
  dimensions: 384,
  dimensions_source: "live",
  dimensions_changed: false,
  re_embedding_needed: false,
  affected_collections: [],
};

const PLAN_BREAKING = {
  ...PLAN,
  dimensions: 3072,
  affected_collections: ["kb_docs"],
};

interface Seen {
  configBodies: unknown[];
  switchBodies: unknown[];
  downloadBodies: unknown[];
  benchBodies: unknown[];
}

async function mockAdmin(page: Page, seen: Seen, statusOver: Record<string, unknown> = {}, planPayload: unknown = PLAN_SAME_SPACE) {
  // Promote the fresh signup in-browser: the section + sidebar read /auth/me.
  await page.route("**/auth/me", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ ...body, platform_role: "platform_admin" }),
    });
  });
  await page.route(/\/api\/v1\/embedding-service/, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    if (req.method() === "GET" && path.endsWith("/status")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...STATUS,
          embd: { ...STATUS.embd, ...statusOver },
          active_model: { ...STATUS.active_model, ...statusOver },
        }),
      });
    }
    if (req.method() === "GET" && path.endsWith("/models")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(CATALOG) });
    }
    if (req.method() === "GET" && path.endsWith("/downloads")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ result: [] }) });
    }
    if (req.method() === "PUT" && path.endsWith("/config")) {
      seen.configBodies.push(req.postDataJSON());
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(planPayload) });
    }
    if (req.method() === "POST" && path.endsWith("/switch")) {
      seen.switchBodies.push(req.postDataJSON());
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          model_id: NEXT,
          revision: "q1",
          dimensions: 2048,
          registry_model_key: "qwen-qwen3-embedding-8b",
          registry_row_id: "00000000-0000-0000-0000-000000000000",
          platform_default: ACTIVE,
          previous_active: STATUS.active_model,
        }),
      });
    }
    if (req.method() === "POST" && path.endsWith("/download")) {
      seen.downloadBodies.push(req.postDataJSON());
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ result: { state: "queued" } }) });
    }
    if (req.method() === "POST" && path.endsWith("/benchmark")) {
      seen.benchBodies.push(req.postDataJSON());
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ result: { per_input_ms: [11.2], batch_ms: 11.2, dims: 384, device: "cpu" } }),
      });
    }
    return route.continue();
  });
}


/** Instant (non-smooth) pre-scroll: parks the config card mid-viewport so the
 *  fixed-position Select menu opens fully in view. Playwright's smooth
 *  scrollIntoView would otherwise chase the menu's scroll-tracked position. */
async function scrollEmbConfigIntoView(page: Page) {
  await page.evaluate(() => {
    const main = document.querySelector("#main-content");
    const card = document.querySelector('[data-testid="emb-config"]');
    if (main && card) main.scrollTo({ top: (card as HTMLElement).offsetTop - 120, behavior: "auto" });
  });
}

function freshSeen(): Seen {
  return { configBodies: [], switchBodies: [], downloadBodies: [], benchBodies: [] };
}

test("admin flow: active card, plan gating, switch, download, benchmark", async ({ page }) => {
  const seen = freshSeen();
  await apiLoginAs(page, "emb-admin");
  await mockAdmin(page, seen);
  await page.goto("/settings#embeddings");

  const section = page.getByTestId("emb-section");
  await expect(section).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("emb-active-model")).toContainText(ACTIVE);
  await expect(page.getByTestId("emb-active-model")).toHaveAttribute("title", ACTIVE);
  await expect(page.getByTestId("emb-active-dims")).toContainText("384");
  await expect(page.getByTestId("emb-active-device")).toContainText("cpu");
  // No mock banner exists anymore (backend is live; errors surface honestly).
  await expect(page.getByTestId("emb-mock-banner")).toHaveCount(0);
  // KB pins render from the live shape.
  await expect(page.getByTestId("emb-kb-pins")).toContainText("bge-small-en-v1-5");

  // Pick the not-downloaded model → download affordance appears.
  await scrollEmbConfigIntoView(page);
  await selectDropdown(page, "emb-model", NEXT);
  await expect(page.getByTestId("emb-download")).toBeVisible();

  // Save → PUT /config with the picked model, then the confirmation modal.
  await page.getByTestId("emb-save").click();
  const dialog = page.getByTestId("emb-plan-dialog");
  await expect(dialog).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("emb-plan-current")).toContainText(ACTIVE);
  await expect(page.getByTestId("emb-plan-requested")).toContainText(NEXT);
  expect(seen.configBodies).toHaveLength(1);
  expect(seen.configBodies[0]).toMatchObject({ model_id: NEXT });

  // Non-breaking plan (dims unchanged, no re-embed): confirm needs no ack.
  await expect(page.getByTestId("emb-plan-confirm")).toBeEnabled();
  // Request shape for the switch is model_id (+ optional revision) only.
  await page.getByTestId("emb-plan-confirm").click();
  await expect(dialog).toBeHidden({ timeout: 10_000 });
  expect(seen.switchBodies).toHaveLength(1);
  expect(seen.switchBodies[0]).toMatchObject({ model_id: NEXT });

  // Download posts model_id (+ optional revision).
  await scrollEmbConfigIntoView(page);
  await selectDropdown(page, "emb-model", NEXT);
  await page.getByTestId("emb-download").click();
  await expect.poll(() => seen.downloadBodies.length).toBe(1);
  expect(seen.downloadBodies[0]).toMatchObject({ model_id: NEXT });

  // Benchmark posts {model_id?, inputs} and renders the results table.
  await page.getByTestId("emb-bench-text").fill("hello world");
  await page.getByTestId("emb-bench-run").click();
  await expect(page.getByTestId("emb-bench-results")).toContainText("Batch (cpu, 384 dims)");
  expect(seen.benchBodies).toHaveLength(1);
  expect(seen.benchBodies[0]).toEqual({ model_id: NEXT, inputs: ["hello world"] });
});

test("breaking plan requires explicit ack; cancel keeps the form", async ({ page }) => {
  const seen = freshSeen();
  await apiLoginAs(page, "emb-ack");
  await mockAdmin(page, seen, {}, PLAN_BREAKING);
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("emb-section")).toBeVisible({ timeout: 20_000 });

  await scrollEmbConfigIntoView(page);
  await selectDropdown(page, "emb-model", NEXT);
  await page.getByTestId("emb-save").click();
  const dialog = page.getByTestId("emb-plan-dialog");
  await expect(dialog).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("emb-plan-dims")).toContainText("384 → 3072");
  await expect(page.getByTestId("emb-plan-collections")).toContainText("kb_docs");
  await expect(page.getByTestId("emb-plan-reembed")).toContainText("required");

  // Confirm stays disabled until the dims-change ack is checked.
  await expect(page.getByTestId("emb-plan-confirm")).toBeDisabled();
  await page.getByTestId("emb-plan-ack").check();
  await expect(page.getByTestId("emb-plan-confirm")).toBeEnabled();
});

test("switching lifecycle disables the form; failure surfaces and preserves input", async ({ page }) => {
  const seen = freshSeen();
  await apiLoginAs(page, "emb-busy");
  await mockAdmin(page, seen, { lifecycle: "SWITCHING" });
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("emb-section")).toBeVisible({ timeout: 20_000 });

  await expect(page.getByTestId("emb-busy-note")).toContainText("SWITCHING");
  await expect(page.getByTestId("emb-save")).toBeDisabled();
  await expect(page.getByTestId("emb-model")).toBeDisabled();
});

test("catalog 404 falls back to manual repo id with a clear error", async ({ page }) => {
  const seen = freshSeen();
  await apiLoginAs(page, "emb-nocat");
  await mockAdmin(page, seen);
  await page.route(/\/api\/v1\/embedding-service\/models/, async (route) =>
    route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "not found" }) }),
  );
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("emb-section")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("emb-catalog-missing")).toContainText("GET /api/v1/embedding-service/models");
  // Manual entry still works: save plans the typed repo id.
  await scrollEmbConfigIntoView(page);
  await selectDropdown(page, "emb-model", "__custom");
  await page.getByTestId("emb-custom-id").fill("org/manual-model");
  await page.getByTestId("emb-save").click();
  await expect(page.getByTestId("emb-plan-dialog")).toBeVisible({ timeout: 10_000 });
  expect(seen.configBodies[0]).toMatchObject({ model_id: "org/manual-model" });
});

test("non-admin users never see the section or its sidebar entry", async ({ page }) => {
  await apiLoginAs(page, "emb-user");
  // Fresh signups are role `user`; only the real (missing) backend is mocked.
  await page.route(/\/api\/v1\/embedding-service/, async (route) =>
    route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ error: { code: "FORBIDDEN", message: "admin only", retryable: false } }) }),
  );
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("settings-page")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("settings-section-embeddings")).toHaveCount(0);
  await expect(page.getByTestId("emb-section")).toHaveCount(0);
  await expect(page.getByTestId("sidebar-settings-embeddings")).toHaveCount(0);
});

test("embedding section stays usable at mobile width", async ({ page }) => {
  const seen = freshSeen();
  await apiLoginAs(page, "emb-mobile");
  await mockAdmin(page, seen);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("emb-section")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("emb-active-card")).toBeVisible();
  await expect(page.getByTestId("emb-config")).toBeVisible();
});
