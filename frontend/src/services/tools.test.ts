import { afterEach, describe, expect, it, vi } from "vitest";
import {
  approveToolApproval,
  bindToolCredential,
  createMcpServer,
  createTool,
  discoverMcpServer,
  isToolUnavailable,
  listMcpServers,
  listTools,
  patchTool,
  testInvokeTool,
} from "@/services/tools";
import { ApiError } from "@/services/api";

function jsonResponse(body: unknown, headers: Record<string, string> = {}, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("tools service", () => {
  it("pages bare-array lists with the cursor header", async () => {
    const seen: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string) => {
        seen.push(url);
        if (url.includes("/mcp-servers")) return jsonResponse([{ id: "m-1" }]);
        return jsonResponse([{ id: "t-1" }], { "X-Next-Cursor": "c1" });
      }),
    );
    const tools = await listTools({});
    const servers = await listMcpServers({});
    expect(tools.items).toEqual([{ id: "t-1" }]);
    expect(tools.nextCursor).toBe("c1");
    expect(servers.items).toEqual([{ id: "m-1" }]);
    expect(seen[0]).toContain("/api/v1/tools?");
    expect(seen[1]).toContain("/api/v1/mcp-servers?");
  });

  it("creates tools and mcp servers with backend field names", async () => {
    const sent: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
        sent.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ id: "x" }), { status: 201 });
      }),
    );
    await createTool({ name: "fetch", kind: "http", risk: "low" });
    await createMcpServer({ name: "m", base_url: "https://mcp/x", transport: "streamable-http" });
    expect(sent[0]).toMatchObject({ name: "fetch", kind: "http" });
    expect(sent[1]).toMatchObject({ transport: "streamable-http" });
  });

  it("binds credentials by secret id and test-invokes with args", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
        calls.push({ url, body: JSON.parse(String(init?.body)) });
        return jsonResponse({ tool_id: "t-1", status: "ok", approval_id: "ap-1" });
      }),
    );
    await bindToolCredential("t-1", "s-1");
    const out = await testInvokeTool("t-1", { args: { q: 1 } });
    expect(calls[0].url).toContain("/api/v1/tools/t-1/credential");
    expect(calls[0].body).toEqual({ secret_id: "s-1" });
    expect(calls[1].url).toContain("/api/v1/tools/t-1/test-invoke");
    expect(out.approval_id).toBe("ap-1");
    await approveToolApproval("ap-1");
    expect(calls[2].url).toContain("/api/v1/tools/approvals/ap-1/approve");
    expect(calls[2].body).toEqual({ comment: null });
  });

  it("sends the endpoint field on create/update/test-invoke (Phase 4/5)", async () => {
    const calls: Array<{ url: string; body: unknown; init?: RequestInit }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
        calls.push({ url, body: JSON.parse(String(init?.body)), init });
        if (url.includes("/test-invoke")) {
          return jsonResponse({ tool_id: "t-1", status: "ok", approval_id: null });
        }
        return new Response(JSON.stringify({ id: "t-1" }), { status: 201 });
      }),
    );
    await createTool({ name: "hook", kind: "http", endpoint: "https://hooks.example.com/x" });
    expect(calls[0].body).toMatchObject({ endpoint: "https://hooks.example.com/x" });
    // env clear: null endpoint clears the stored HTTP endpoint on update.
    await patchTool("t-1", { endpoint: null });
    expect(calls[1].url).toContain("/api/v1/tools/t-1");
    expect(calls[1].body).toEqual({ endpoint: null });
    // test-invoke: explicit endpoint override rides along; default is null.
    await testInvokeTool("t-1", { args: {}, endpoint: "https://other.example.com/y" });
    expect(calls[2].body).toEqual({ args: {}, endpoint: "https://other.example.com/y" });
    await testInvokeTool("t-1", {});
    expect(calls[3].body).toEqual({ args: {}, endpoint: null });
  });

  it("listPaged rides cookie credentials via apiFetch (no Authorization header)", async () => {
    const inits: Array<RequestInit | undefined> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
        inits.push(init);
        return jsonResponse([{ id: "t-1" }], { "X-Next-Cursor": "c2" });
      }),
    );
    await listTools({});
    expect(inits).toHaveLength(1);
    expect(inits[0]?.credentials).toBe("include");
    expect(new Headers(inits[0]?.headers).get("authorization")).toBeNull();
  });

  it("discovers mcp servers and treats 404 as unavailable", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse([{ tool_id: "t-9", name: "search" }])),
    );
    const found = await discoverMcpServer("m-1");
    expect(found).toEqual([{ tool_id: "t-9", name: "search" }]);
    expect(isToolUnavailable(new ApiError(404, "x", null, "404"))).toBe(true);
  });
});
