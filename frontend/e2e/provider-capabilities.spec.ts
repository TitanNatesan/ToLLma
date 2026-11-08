// Provider embedding UI against the REAL registry routes (fully mocked
// responses in EmbeddingModelRead / EmbeddingTestRead shapes; only auth is real).
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs, selectDropdown } from "./helpers";

const PROVIDER_ID = "prov-capab-1";
const EMB_KEY = "mock-embed-3-large";
const DEFAULT_KEY = "mock-default-embed";

function modelBase(over: Record<string, unknown>) {
  return {
    id: "m-x",
    provider_id: PROVIDER_ID,
    model_id: "mock-x",
    name: "Mock X",
    description: null,
    endpoint_type: "chat_completions",
    primary_endpoint: "chat_completions",
    supported_endpoints: ["chat_completions"],
    input_price: "2",
    output_price: "8",
    cache_read_price: "0",
    cache_write_price: "0",
    supports_text: true,
    supports_vision: false,
    supports_audio_input: false,
    supports_audio_output: false,
    supports_image_generation: false,
    supports_tool_calling: false,
    supports_reasoning: false,
    supports_embeddings: false,
    supports_streaming: true,
    context_window: 128000,
    max_output_tokens: 4096,
    release_date: null,
    repository_model_key: null,
    metadata: {},
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...over,
  };
}

const PROVIDER = {
  id: PROVIDER_ID,
  name: "Capab Provider",
  provider_type: "OPENAI",
  credentials_masked: { api_key: "sk-…test" },
  metadata: {},
  is_active: true,
  validation_status: "valid",
  validation_message: "ok",
  last_validated_at: "2026-01-01T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const MODELS = [
  modelBase({ id: "m-chat", model_id: "mock-chat", name: "Mock Chat" }),
];

function embRow(over: Record<string, unknown>) {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    model_key: DEFAULT_KEY,
    provider: "local",
    version: "1",
    // Non-admin view: backend nulls connection details.
    deployment_ref: null,
    dimensions: 1024,
    modalities: ["text"],
    metric: "cosine",
    encoding_format: "float",
    query_prefix: "",
    doc_prefix: "",
    normalize: true,
    max_input_chars: 2000,
    max_batch: 128,
    scope: "platform",
    status: "active",
    is_active: true,
    price_per_million: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...over,
  };
}

const EMB_ROWS = [
  embRow({}),
  embRow({
    id: "22222222-2222-4222-8222-222222222222",
    model_key: EMB_KEY,
    dimensions: 3072,
  }),
];

async function mockCapabilities(page: Page) {
  for (const pattern of ["**/api/v1/providers", "**/api/v1/providers?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([PROVIDER]) });
    });
  }
  for (const pattern of ["**/api/v1/models", "**/api/v1/models?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(MODELS) }),
    );
  }
  // Regex: a trailing `*` glob would not cross `/`, so `/default` and
  // `/{key}/test` would bypass the mock and hit the real backend.
  await page.route(/\/api\/v1\/embedding-models/, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST" && url.pathname.endsWith("/test")) {
      const key = decodeURIComponent(url.pathname.split("/").slice(-2, -1)[0] ?? "");
      const row = EMB_ROWS.find((r) => r.model_key === key);
      if (!row || typeof row.dimensions !== "number") {
        return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "MODEL_UNAVAILABLE", message: "inactive", retryable: true } }) });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        // Real EmbeddingTestRead shape: dims + latency only, never vectors.
        body: JSON.stringify({ dims: row.dimensions, latency_ms: 42.5, model_key: key }),
      });
    }
    if (url.pathname.endsWith("/default")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(EMB_ROWS[0]) });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(EMB_ROWS) });
  });
}

test("embedding registry probe, redacted deployment, OCR gap note", async ({ page }) => {
  await apiLoginAs(page, "capab");
  await mockCapabilities(page);

  await page.goto(`/providers?provider=${PROVIDER_ID}`);
  const embSection = page.getByTestId(`embedding-section-${PROVIDER_ID}`);
  await expect(embSection).toBeVisible();
  await expect(embSection).toContainText("Personal");

  // Platform default summary + redacted deployment (non-admin view).
  await expect(page.getByTestId(`embedding-default-${PROVIDER_ID}`)).toContainText(DEFAULT_KEY);
  await expect(page.getByTestId(`embedding-deployment-${PROVIDER_ID}`)).toContainText("redacted");

  // Probe the non-default registry model via POST .../test.
  await selectDropdown(page, `embedding-model-${PROVIDER_ID}`, EMB_KEY);
  await expect(page.getByTestId(`embedding-test-${PROVIDER_ID}`)).toBeEnabled();
  await page.getByTestId(`embedding-test-${PROVIDER_ID}`).click();
  await expect(page.getByTestId(`embedding-test-result-${PROVIDER_ID}`)).toContainText("3072 dims");

  // OCR has no backend route: honest gap note, scope chip kept.
  const ocrSection = page.getByTestId(`ocr-section-${PROVIDER_ID}`);
  await expect(ocrSection).toContainText("No per-provider OCR endpoint");
  await expect(ocrSection).toContainText("Personal");

  // Fresh signup is not a platform admin: defaults panel stays hidden.
  await expect(page.getByTestId("platform-defaults")).toHaveCount(0);
});

test("capability sections stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "capab-m");
  await mockCapabilities(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/providers?provider=${PROVIDER_ID}`);
  await expect(page.getByTestId(`embedding-section-${PROVIDER_ID}`)).toBeVisible();
  await expect(page.getByTestId(`ocr-section-${PROVIDER_ID}`)).toBeVisible();
});
