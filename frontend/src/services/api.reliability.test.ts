import { afterEach, describe, expect, it, vi } from "vitest";
import { getProviderReliability } from "@/services/api";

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

describe("provider reliability client", () => {
  it("reads the breaker + health snapshot for one provider", async () => {
    const reliability = {
      provider_id: "p1",
      breaker: { state: "closed", failures: 0, open: false, threshold: 5, open_ttl_seconds: 30 },
      validation_status: "valid",
      validation_message: null,
      last_validated_at: "2026-01-01T00:00:00Z",
      timeout_seconds: 120,
    };
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(reliability)));
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://api:8000";

    const res = await getProviderReliability("p1");
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe("http://api:8000/api/v1/providers/p1/reliability");
    expect(res.breaker.state).toBe("closed");
    expect(res.validation_status).toBe("valid");
  });
});
