import { afterEach, describe, expect, it, vi } from "vitest";
import {
  approveRunApproval,
  cancelAgentRun,
  listRunApprovals,
  rejectRunApproval,
  subscribeRunEvents,
  testInvokeAgent,
} from "@/services/agentRuns";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("agent-runs service", () => {
  it("test-invokes via the session endpoint with an idempotency key", async () => {
    let headers: Headers | undefined;
    let sent: unknown = null;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
        headers = new Headers(init?.headers);
        sent = JSON.parse(String(init?.body));
        return jsonResponse({ id: "run-1", status: "queued" }, 202);
      }),
    );
    await testInvokeAgent({ agent_id: "a-1", input: "hi", version_no: 2 });
    expect(headers?.get("Idempotency-Key")).toBeTruthy();
    expect(sent).toMatchObject({ agent_id: "a-1", input: "hi", version_no: 2 });
  });

  it("approves/rejects with the reason comment; cancels live runs", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
        calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
        return jsonResponse({ id: "run-1", status: "succeeded" });
      }),
    );
    await approveRunApproval("ap-1", "looks safe");
    await rejectRunApproval("ap-2", "too risky");
    await cancelAgentRun("run-9");
    expect(calls[0].url).toContain("/api/v1/agent-runs/approvals/ap-1/approve");
    expect(calls[0].body).toEqual({ comment: "looks safe" });
    expect(calls[1].url).toContain("/api/v1/agent-runs/approvals/ap-2/reject");
    expect(calls[1].body).toEqual({ comment: "too risky" });
    expect(calls[2].url).toContain("/api/v1/agent-runs/run-9/cancel");
  });

  it("lists approvals per run (no global inbox endpoint)", async () => {
    let url = "";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (u: string) => {
        url = u;
        return jsonResponse([{ id: "ap-1", status: "pending" }]);
      }),
    );
    const rows = await listRunApprovals("run-1");
    expect(url).toContain("/api/v1/agent-runs/run-1/approvals");
    expect(rows).toEqual([{ id: "ap-1", status: "pending" }]);
  });

  it("parses SSE event frames", async () => {
    const sse =
      "event: step.finished\ndata: {\"seq\": 1, \"kind\": \"tool\", \"status\": \"ok\"}\n\n" +
      "event: run.finished\ndata: {\"status\": \"succeeded\"}\n\n";
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode(sse));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream)));
    const seen: Array<{ event: string; data: unknown }> = [];
    await subscribeRunEvents("run-1", new AbortController().signal, (e) => seen.push(e));
    expect(seen.map((e) => e.event)).toEqual(["step.finished", "run.finished"]);
    expect(seen[0].data).toMatchObject({ seq: 1 });
  });
});
