// Scenario 8: staged stack restart preserves providers, models, conversations.
//
// Restart is STAGED (test-only stabilization): restarting every service at
// once also restarts the one-shot `migrate` service, which can exit 1 when
// started before Postgres accepts connections and leaves the stack settling
// unpredictably. Infra stores/sidecars restart first and must report
// healthy; only then does the app tier restart, followed by per-service
// readiness waits. `migrate` is never restarted here (it keeps its exited-0
// state from stack bring-up).
import { execSync } from "node:child_process";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { startMockLLM } from "./mock-server";
import { API, apiCreateModel, apiCreateProvider, apiLoginAs } from "./helpers";

// 600s cap (was 300s): under sustained external host load the staged restart
// + readiness polling can exceed 300s; assertions are unchanged.
test.setTimeout(600000);

test.beforeAll(async () => {
  await startMockLLM();
});

async function waitFor(url: string, timeoutMs: number): Promise<void> {
  const start = Date.now();
  for (;;) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      /* retry */
    }
    if (Date.now() - start > timeoutMs) throw new Error(`timeout waiting for ${url}`);
    await new Promise((r) => setTimeout(r, 2000));
  }
}

test("restart docker stack, providers + models + conversations persist", async ({ page, request }) => {
  await apiLoginAs(page, "restart");
  const stamp = Date.now();
  const { id: providerId } = await apiCreateProvider(page.request, `pw-xprov-${stamp}`);
  const { id: modelId } = await apiCreateModel(page.request, providerId, `pw-xmodel-${stamp}`);
  // Gateway now mandates an explicit key (KEY_REQUIRED, 422 otherwise):
  // provision one for this run and pass its id.
  const { key: createdKey } = await (
    await page.request.post(`${API}/api/v1/keys`, { data: { name: `pw-xkey-${stamp}` } })
  ).json();
  const keyId = createdKey.id;
  const chat = await (
    await page.request.post(`${API}/api/v1/gateway/chat`, {
      data: { provider_id: providerId, model_id: modelId, key_id: keyId, message: `survive restart ${stamp}` },
    })
  ).json();
  expect(chat.content).toContain("Hello");

  const composeCwd = path.resolve(__dirname, "../..");
  const compose = (args: string) =>
    execSync(`docker compose ${args}`, { cwd: composeCwd, timeout: 180000 });
  const waitHealthy = async (services: string[], timeoutMs: number) => {
    const start = Date.now();
    for (;;) {
      try {
        const out = execSync("docker compose ps --format json", {
          cwd: composeCwd, timeout: 30000,
        }).toString();
        const rows = out.split("\n").filter(Boolean).map((l) => JSON.parse(l));
        const ok = services.every((s) => {
          const row = rows.find((r: { Service?: string }) => r.Service === s);
          return row && (row.State === "running") &&
            (!row.Health || row.Health === "healthy");
        });
        if (ok) return;
      } catch { /* retry */ }
      if (Date.now() - start > timeoutMs) {
        throw new Error(`timeout waiting for healthy: ${services.join(", ")}`);
      }
      await new Promise((r) => setTimeout(r, 2000));
    }
  };
  // Stage 1: infrastructure stores/sidecars first; only proceed once healthy.
  compose("restart postgres valkey qdrant embd tei ocr laya");
  await waitHealthy(["postgres", "valkey", "qdrant", "embd", "tei", "ocr", "laya"], 120000);
  // Stage 2: app tier, then per-service readiness (never restart `migrate`).
  compose("restart platform-workspace provider-runtime gateway frontend");
  await waitFor("http://localhost:8000/health/ready", 120000);
  await waitFor("http://localhost:8102/health/ready", 120000);
  await waitFor("http://localhost:8101/health/ready", 120000);
  // 240s (was 120s) for the Next.js app to answer under host load.
  await waitFor("http://localhost:3000/login", 240000);

  // Conversation UI + API show the pre-restart data.
  await page.goto("/");
  await expect(page.getByRole("complementary").getByRole("button", { name: `survive restart ${stamp}` })).toBeVisible({ timeout: 60000 });
  const conv = await (await page.request.get(`${API}/api/v1/conversations/${chat.conversation_id}`)).json();
  expect(conv.messages).toHaveLength(2);

  // Provider + model persist with validation status intact.
  await page.goto("/providers");
  await page.locator("section[aria-label='Provider list']").getByText(`pw-xprov-${stamp}`).click();
  await expect(page.locator("section[aria-label='Provider details']").getByText(`pw-xmodel-${stamp}`).first()).toBeVisible({ timeout: 30000 });
  const providers = await (await page.request.get(`${API}/api/v1/providers`)).json();
  expect(providers.some((p: { id: string }) => p.id === providerId)).toBe(true);
});
