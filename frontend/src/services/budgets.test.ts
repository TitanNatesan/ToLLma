import { afterEach, describe, expect, it, vi } from "vitest";
import {
  budgetErrorMessage,
  createBudgetPool,
  deleteBudgetPool,
  getBudgetPool,
  isBudgetStatus,
  listBudgetPoolEvents,
  listBudgetPools,
  patchBudgetPool,
} from "@/services/budgets";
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
  const { status = 200, statusText = "OK" } = init;
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      statusText,
      headers: { "Content-Type": "application/json" },
    }),
  );
  vi.stubGlobal("fetch", fetchMock);
  delete process.env.BACKEND_URL;
  process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
  return fetchMock;
}

const POOL = {
  id: "11111111-1111-1111-1111-111111111111",
  scope_type: "user",
  scope_id: "22222222-2222-2222-2222-222222222222",
  window: "rolling",
  limit_usd: "10.00",
  notify_at_pct: 80,
  spent_micros: 2500000,
  balance_micros: 7500000,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

describe("budgets client", () => {
  it("lists pools from the collection URL", async () => {
    const fetchMock = mockFetch([POOL]);
    const pools = await listBudgetPools();
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api:8000/api/v1/budgets/pools",
      expect.anything(),
    );
    expect(pools).toEqual([POOL]);
  });

  it("creates a pool with the full scope/window/limit contract", async () => {
    const fetchMock = mockFetch(POOL, { status: 201 });
    const pool = await createBudgetPool({
      scope_type: "user",
      scope_id: POOL.scope_id,
      window: "rolling",
      limit_usd: 10,
      notify_at_pct: 80,
    });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toMatchObject({
      scope_type: "user",
      window: "rolling",
      limit_usd: 10,
    });
    expect(pool.id).toBe(POOL.id);
  });

  it("reads, patches and deletes by encoded id", async () => {
    mockFetch(POOL);
    await getBudgetPool(POOL.id);
    const getUrl = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0] as string;
    expect(getUrl).toBe(`http://api:8000/api/v1/budgets/pools/${POOL.id}`);

    mockFetch({ ...POOL, limit_usd: "20.00" });
    const patched = await patchBudgetPool(POOL.id, { limit_usd: 20 });
    expect(patched.limit_usd).toBe("20.00");

    mockFetch(null, { status: 204 });
    await expect(deleteBudgetPool(POOL.id)).resolves.toBeUndefined();
  });

  it("lists events with the limit query param", async () => {
    const events = [{ id: "e1", pool_id: POOL.id, kind: "threshold_exceeded", created_at: POOL.created_at }];
    const fetchMock = mockFetch(events);
    const rows = await listBudgetPoolEvents(POOL.id, 25);
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe(`http://api:8000/api/v1/budgets/pools/${POOL.id}/events?limit=25`);
    expect(rows).toEqual(events);
  });

  it("never synthesizes hostname:8000 for non-localhost hosts", async () => {
    vi.stubGlobal("window", { location: { hostname: "app.example.com", protocol: "https:" } });
    const fetchMock = mockFetch([POOL]);
    await listBudgetPools();
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe("http://api:8000/api/v1/budgets/pools");
    expect(url).not.toContain("app.example.com");
  });

  it("maps backend detail strings and status codes to messages", () => {
    expect(budgetErrorMessage(new ApiError(404, "Not Found", { detail: "gone" }, "x"))).toBe("gone");
    expect(budgetErrorMessage(new ApiError(404, "Not Found", {}, "x"))).toBe(
      "This budget pool no longer exists.",
    );
    expect(
      budgetErrorMessage(new ApiError(422, "Unprocessable", { detail: [{ msg: "bad limit" }] }, "x")),
    ).toBe("bad limit");
    expect(budgetErrorMessage(new Error("boom"))).toBe("boom");
    expect(isBudgetStatus(new ApiError(404, "nf", null, "x"), 404)).toBe(true);
    expect(isBudgetStatus(new Error("x"), 404)).toBe(false);
  });
});
