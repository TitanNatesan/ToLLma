// Knowledge UI against REAL backend KB shapes (schemas.py + models/kb.py:
// DocumentRead has no job_id, JobRead stages end in done/failed,
// RetrieveTestOut carries citations[] + refs_only). Calls are intercepted;
// only auth is real.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const MODEL_A = "11111111-1111-1111-1111-111111111111";
const MODEL_B = "22222222-2222-2222-2222-222222222222";

// Mirrors providerCapabilities.EmbeddingModel; servable (active + verified dims).
const EMBED_MODEL = {
  id: MODEL_A,
  model_key: "test-embed",
  provider: "local",
  version: "1",
  deployment_ref: null,
  dimensions: 384,
  modalities: ["text"],
  metric: "cosine",
  encoding_format: "float",
  query_prefix: "",
  doc_prefix: "",
  normalize: true,
  max_input_chars: null,
  max_batch: null,
  scope: "platform",
  status: "active",
  is_active: true,
  price_per_million: 0,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const KB1 = {
  id: "kb-1",
  name: "support-docs",
  owner_user_id: "user-1",
  owner_org_id: null,
  embedding_model_id: MODEL_A,
  chunking_config: {},
  retrieval_config: { top_k: 5, score_threshold: 0.0 },
  retention_days: null,
  dual_write_model_id: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const DOCS = [
  { id: "doc-1", kb_id: "kb-1", filename: "faq.pdf", mime: "application/pdf", size_bytes: 48210, storage_uri: "kb/kb-1/doc-1", content_hash: "aaa", version_no: 2, status: "ready", error: null, provenance: null, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z" },
  { id: "doc-2", kb_id: "kb-1", filename: "broken.txt", mime: "text/plain", size_bytes: 12, storage_uri: "kb/kb-1/doc-2", content_hash: "bbb", version_no: 1, status: "failed", error: "unsupported mime", provenance: null, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-02T00:00:00Z" },
];

const MIGRATION = {
  id: "mig-1",
  kb_id: "kb-1",
  from_model_id: MODEL_A,
  to_model_id: MODEL_B,
  state: "in_progress",
  total_chunks: 10,
  indexed_chunks: 7,
  validation: null,
  dual_write: true,
  cut_over_at: null,
};

async function mockKb(page: Page) {
  const created: { body: { name: string; embedding_model_id: string } | null } = { body: null };
  // Default route first; exact globs don't overlap (list glob has no /default suffix).
  await page.route("**/api/v1/embedding-models/default", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(EMBED_MODEL) }),
  );
  await page.route("**/api/v1/embedding-models", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([EMBED_MODEL]) }),
  );
  for (const pattern of ["**/api/v1/kb", "**/api/v1/kb?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string; embedding_model_id: string };
        created.body = body;
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...KB1, id: "kb-new", name: body.name, embedding_model_id: body.embedding_model_id }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([KB1]) });
    });
  }
  await page.route("**/api/v1/kb/kb-1", async (route) => {
    const method = route.request().method();
    if (method === "PATCH") {
      const body = route.request().postDataJSON() as { retrieval_config?: unknown };
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...KB1, retrieval_config: body.retrieval_config ?? KB1.retrieval_config }) });
    }
    if (method === "DELETE") return route.fulfill({ status: 204, body: "" });
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(KB1) });
  });
  for (const pattern of ["**/api/v1/kb/kb-1/documents", "**/api/v1/kb/kb-1/documents?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        return route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ document_id: "doc-new", version_no: 1, job_id: "job-new", status: "uploaded" }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(DOCS) });
    });
  }
  await page.route("**/api/v1/kb/kb-1/documents/doc-1/reindex", async (route) =>
    route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ document_id: "doc-1", job_id: "job-re", status: "uploaded" }) }),
  );
  await page.route("**/api/v1/kb/kb-1/documents/doc-1", async (route) =>
    route.fulfill({ status: 204, body: "" }),
  );
  await page.route("**/api/v1/kb/kb-1/embedding-migration", async (route) => {
    if (route.request().method() === "POST") {
      return route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify(MIGRATION) });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(MIGRATION) });
  });
  for (const [action, state] of [["cutover", "cut_over"], ["rollback", "rolled_back"], ["retire", "retired"]] as const) {
    await page.route(`**/api/v1/kb/kb-1/embedding-migration/${action}`, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...MIGRATION, state, total_chunks: 10, indexed_chunks: 10 }) }),
    );
  }
  await page.route("**/api/v1/kb/kb-1/retrieve-test", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        kb_id: "kb-1",
        citations: [
          { kb_id: "kb-1", doc_id: "doc-1", chunk_id: "chunk-aaa", chunk_no: 3, score: 0.91, page_no: 2, section: "refunds", text: "Refunds are issued within 30 days." },
          { kb_id: "kb-1", doc_id: "doc-1", chunk_id: "chunk-bbb", chunk_no: 5, score: 0.72, page_no: null, section: null, text: null },
        ],
        latency_ms: 42.5,
        model_key: "e5-large-v2",
        refs_only: false,
      }),
    }),
  );
  return created;
}

test("knowledge list renders and creates", async ({ page }) => {
  await apiLoginAs(page, "kb");
  const created = await mockKb(page);

  await page.goto("/knowledge");
  await expect(page.getByTestId("knowledge-page")).toBeVisible();
  await expect(page.getByTestId("kb-row-kb-1")).toContainText("support-docs");

  await page.getByTestId("kb-new").click();
  await page.getByTestId("kb-name").fill("new-mocked");
  await expect(page.getByTestId("kb-embedding-model")).toContainText("test-embed");
  await page.getByTestId("kb-embedding-model").click();
  await page.getByRole("option", { name: /test-embed/ }).click();
  await page.getByTestId("kb-create-submit").click();
  await expect(page.getByTestId("kb-create-dialog")).toHaveCount(0);
  expect(created.body).toMatchObject({ name: "new-mocked", embedding_model_id: MODEL_A });
});

test("knowledge detail shows documents, migration, retrieval config, and retrieve-test", async ({ page }) => {
  await apiLoginAs(page, "kb-detail");
  await mockKb(page);

  await page.goto("/knowledge/kb-1");
  await expect(page.getByTestId("kb-detail-page")).toBeVisible();
  await expect(page.getByTestId("kb-meta")).toContainText(MODEL_A.slice(0, 8));

  // Documents: statuses, versions, error surfaced (no job chips — DocumentRead has no job_id).
  await expect(page.getByTestId("doc-row-doc-1")).toContainText("faq.pdf");
  await expect(page.getByTestId("doc-row-doc-1")).toContainText("v2");
  await expect(page.getByTestId("doc-row-doc-2")).toContainText("failed");
  await expect(page.getByTestId("doc-error-doc-2")).toContainText("unsupported mime");

  // Reindex queues a new job (mocked 202 → toast, no crash).
  await page.getByTestId("doc-reindex-doc-1").click();

  // Migration panel: state + progress + validation-less backfill.
  await expect(page.getByTestId("migration-state")).toContainText("in progress");
  await expect(page.getByTestId("migration-target")).toContainText(MODEL_B.slice(0, 8));
  await expect(page.getByTestId("migration-progress")).toHaveAttribute("aria-valuenow", "70");
  await page.getByTestId("migration-to-model").fill(MODEL_B);
  await page.getByTestId("migration-start").click();

  // Retrieval config editor saves (mocked PATCH).
  await expect(page.getByTestId("retrieval-config-input")).toHaveValue(/top_k/);
  await page.getByTestId("retrieval-config-input").fill('{"top_k": 8}');
  await page.getByTestId("retrieval-config-save").click();

  // Retrieve-test playground renders citations.
  await page.getByTestId("retrieve-query").fill("refund policy");
  await page.getByTestId("retrieve-run").click();
  await expect(page.getByTestId("retrieve-hit-chunk-aaa")).toContainText("doc-1".slice(0, 8));
  await expect(page.getByTestId("retrieve-hit-chunk-aaa")).toContainText("0.910");
  await expect(page.getByTestId("retrieve-hits")).toContainText("chunk");
});

test("knowledge deletion confirms on list and detail", async ({ page }) => {
  await apiLoginAs(page, "kb-delete");
  await mockKb(page);

  await page.goto("/knowledge");
  await page.getByTestId("kb-delete-kb-1").click();
  await expect(page.getByText("soft-deleted")).toBeVisible();

  await page.goto("/knowledge/kb-1");
  await expect(page.getByTestId("kb-detail-page")).toBeVisible();
  await page.getByTestId("doc-delete-doc-1").click();
  await expect(page.getByText("tombstoned")).toBeVisible();
});

test("knowledge pages stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "kb-m");
  await mockKb(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/knowledge");
  await expect(page.getByTestId("knowledge-page")).toBeVisible();
  await expect(page.getByTestId("kb-row-kb-1")).toBeVisible();

  await page.goto("/knowledge/kb-1");
  await expect(page.getByTestId("kb-detail-page")).toBeVisible();
  await expect(page.getByTestId("documents-card")).toBeVisible();
  await expect(page.getByTestId("migration-card")).toBeVisible();
  await expect(page.getByTestId("retrieval-config-card")).toBeVisible();
  await expect(page.getByTestId("retrieve-playground")).toBeVisible();
});

test("knowledge list shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "kb-404");
  for (const pattern of ["**/api/v1/kb", "**/api/v1/kb?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ success: false, error: { code: "NOT_FOUND", message: "nope", retryable: false, timestamp: "" } }) }),
    );
  }
  await page.goto("/knowledge");
  await expect(page.getByTestId("kb-unavailable")).toContainText("aren't available yet");
});
