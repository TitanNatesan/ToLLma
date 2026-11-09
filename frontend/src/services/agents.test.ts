import { afterEach, describe, expect, it, vi } from "vitest";
import {
  archiveAgentVersion,
  createAgentVersion,
  createSecret,
  isAgentUnavailable,
  listAgents,
  newIdempotencyKey,
  publishAgentVersion,
  rollbackAgentVersion,
  rotateSecret,
  shouldPollRun,
} from "@/services/agents";
import { ApiError } from "@/services/api";

function jsonResponse(body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("agents service (backend-exact routes)", () => {
  it("lists agents as a bare array with the next cursor header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse([{ id: "a-1" }], { "X-Next-Cursor": "cur-1" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const page = await listAgents({ owner_org_id: null, limit: 50 });
    expect(page.items).toEqual([{ id: "a-1" }]);
    expect(page.nextCursor).toBe("cur-1");
    expect(fetchMock.mock.calls[0][0]).toContain("/api/v1/agents?limit=50");
  });

  it("publishes/rolls back via pointer-move posts carrying version_no", async () => {
    const seen: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
        seen.push({ url, body: JSON.parse(String(init?.body)) });
        return jsonResponse({ id: "a-1", active_version_no: 2 });
      }),
    );
    await publishAgentVersion("a-1", 2);
    await rollbackAgentVersion("a-1", 1);
    await archiveAgentVersion("a-1", 1);
    expect(seen[0].url).toContain("/api/v1/agents/a-1/publish");
    expect(seen[0].body).toEqual({ version_no: 2 });
    expect(seen[1].url).toContain("/api/v1/agents/a-1/rollback");
    expect(seen[1].body).toEqual({ version_no: 1 });
    expect(seen[2].url).toContain("/api/v1/agents/a-1/archive");
    expect(seen[2].body).toEqual({ version_no: 1 });
  });

  it("creates versions with backend field names (model_config, bindings ids)", async () => {
    let sent: unknown = null;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
        sent = JSON.parse(String(init?.body));
        return new Response(JSON.stringify({ id: "v-1", version_no: 1 }), { status: 201 });
      }),
    );
    await createAgentVersion("a-1", {
      instructions: "Be helpful.",
      model_config: { mode: "explicit", model_id: "m-1" },
      execution_limits: { max_iterations: 5, max_tool_calls: 5, max_cost_usd: 1, max_duration_s: 60 },
      bindings: { tool_ids: ["t-1"], kb_ids: [], policy_ids: [] },
    });
    expect(sent).toMatchObject({
      instructions: "Be helpful.",
      model_config: { mode: "explicit" },
      bindings: { tool_ids: ["t-1"] },
    });
  });

  it("treats 404 as unavailable (backend not live / oracle-hidden)", () => {
    const err = new ApiError(404, "Not Found", null, "GET /api/v1/agents -> 404");
    expect(isAgentUnavailable(err)).toBe(true);
    expect(isAgentUnavailable(new Error("boom"))).toBe(false);
  });

  it("only polls queued/running runs", () => {
    expect(shouldPollRun("queued")).toBe(true);
    expect(shouldPollRun("running")).toBe(true);
    expect(shouldPollRun("awaiting_approval")).toBe(false);
    expect(shouldPollRun("succeeded")).toBe(false);
    expect(newIdempotencyKey().length).toBeGreaterThan(0);
  });
});

describe("secrets client (write-only material)", () => {
  it("sends material on create/rotate but never requires it back", async () => {
    const sent: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
        sent.push(JSON.parse(String(init?.body)));
        expect(url).not.toContain("material");
        return new Response(
          JSON.stringify({ id: "s-1", name: "n", masked_hint: "****" }),
          { status: 201 },
        );
      }),
    );
    const created = await createSecret({ name: "n", kind: "tool", material: "super-secret" });
    const rotated = await rotateSecret("s-1", "even-more-secret");
    // Material goes out; only metadata + fixed mask comes back (never key-derived).
    expect(sent[0]).toMatchObject({ material: "super-secret" });
    expect(sent[1]).toEqual({ material: "even-more-secret" });
    expect(created.masked_hint).toBe("****");
    expect(rotated.masked_hint).toBe("****");
    expect("material" in created).toBe(false);
    expect("material" in rotated).toBe(false);
  });
});
