import { afterEach, describe, expect, it, vi } from "vitest";
import {
  apiKeyErrorMessage,
  getKeyRouting,
  isApiKeyStatus,
  listKeyRoutingDecisions,
  putKeyRouting,
} from "@/services/apiKeys";
import { ApiError } from "@/services/api";

const originalBackendUrl = process.env.BACKEND_URL;
const originalApiUrl = process.env.NEXT_PUBLIC_API_URL;

afterEach(() => {
  vi.unstubAllGlobals();
  if (originalBackendUrl !== undefined) {
    process.env.BACKEND_URL = originalBackendUrl;
  } else {
    delete process.env.BACKEND_URL;
  }
  if (originalApiUrl !== undefined) {
    process.env.NEXT_PUBLIC_API_URL = originalApiUrl;
  } else {
    delete process.env.NEXT_PUBLIC_API_URL;
  }
});

function mockFetch(body: unknown, init: { status?: number; statusText?: string } = {}) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status: init.status ?? 200,
      statusText: init.statusText ?? "OK",
      headers: { "Content-Type": "application/json" },
    }),
  );
  vi.stubGlobal("fetch", fetchMock);
  delete process.env.BACKEND_URL;
  process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
  return fetchMock;
}

const KEY_ID = "33333333-3333-3333-3333-333333333333";

const ROUTING = {
  id: "r1",
  api_key_id: KEY_ID,
  enabled: true,
  default_model: null,
  prefs: {},
  strategy: "cost",
  allow_user_override: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

describe("api keys routing client", () => {
  it("reads the routing switch (null when never configured)", async () => {
    const fetchMock = mockFetch(ROUTING);
    const config = await getKeyRouting(KEY_ID);
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe(`http://api:8000/api/v1/keys/${KEY_ID}/routing`);
    expect(config?.strategy).toBe("cost");

    mockFetch(null);
    await expect(getKeyRouting(KEY_ID)).resolves.toBeNull();
  });

  it("upserts the routing switch via PATCH", async () => {
    const fetchMock = mockFetch({ ...ROUTING, strategy: "latency" });
    const updated = await putKeyRouting(KEY_ID, { enabled: true, strategy: "latency" });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body as string)).toMatchObject({ enabled: true, strategy: "latency" });
    expect(updated.strategy).toBe("latency");
  });

  it("lists routing decisions newest-first with a limit", async () => {
    const decisions = [
      {
        id: "d1",
        api_key_id: KEY_ID,
        request_id: "route-abc",
        candidates: [],
        excluded: [],
        selected_model: "m1",
        selected_provider: "p1",
        strategy: "cost",
        override: null,
        reasons: {},
        latency_ms: 3,
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    const fetchMock = mockFetch(decisions);
    const rows = await listKeyRoutingDecisions(KEY_ID, 10);
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe(`http://api:8000/api/v1/keys/${KEY_ID}/routing/decisions?limit=10`);
    expect(rows).toHaveLength(1);
  });

  it("keeps the shared error helpers status-aware", () => {
    expect(apiKeyErrorMessage(new ApiError(403, "Forbidden", {}, "x"))).toBe(
      "This account cannot manage API keys.",
    );
    expect(isApiKeyStatus(new ApiError(404, "nf", null, "x"), 404)).toBe(true);
    expect(isApiKeyStatus(new Error("x"), 404)).toBe(false);
  });
});
