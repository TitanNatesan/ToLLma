import { afterEach, describe, expect, it, vi } from "vitest";
import {
  attachmentContentUrl,
  classifyChatKeyProblem,
  listChatKeyModels,
  listChatKeys,
  listModels,
  listProviders,
  lookupRepositoryModel,
  policyDenialCopy,
  streamChat,
  streamGeneration,
  uploadChatAttachment,
} from "@/services/api";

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

describe("api client", () => {
  it("builds provider list URL and parses JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([{ id: "1" }])));
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
    const providers = await listProviders();
    expect(fetchMock).toHaveBeenCalledWith("http://api:8000/api/v1/providers", expect.anything());
    expect(providers).toEqual([{ id: "1" }]);
  });

  it("parses SSE deltas, meta and done events", async () => {
    const sse =
      'data: {"conversation_id": "c1"}\n\n' +
      'data: {"delta": "Hello"}\n\n' +
      'data: {"delta": " world"}\n\n' +
      'data: {"done": true, "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}}\n\n';
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode(sse));
        c.close();
      },
    });
    const fetchMock = vi.fn().mockResolvedValue(new Response(stream));
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    const deltas: string[] = [];
    let meta: unknown = null;
    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onMeta: (m) => (meta = m),
        onDelta: (d) => deltas.push(d),
        onDone: (d) => (done = d),
        onError: () => {},
      },
    );
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/gateway/stream");
    expect(meta).toMatchObject({ conversation_id: "c1" });
    expect(deltas.join("")).toBe("Hello world");
    expect(done).toMatchObject({ done: true });
  });

  it("routes snapshot events to onSnapshot (reattach)", async () => {
    const sse =
      'data: {"conversation_id": "c1", "generation_id": "g1", "message_id": "m1", "status": "running"}\n\n' +
      'data: {"content": "partial", "status": "running"}\n\n' +
      'data: {"delta": " rest"}\n\n' +
      'data: {"done": true, "generation_id": "g1", "message_id": "m1", "status": "completed"}\n\n';
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode(sse));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream)));
    let snapshot = "";
    const deltas: string[] = [];
    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onSnapshot: (s) => (snapshot = s),
        onDelta: (d) => deltas.push(d),
        onDone: (d) => (done = d),
        onError: () => {},
      },
    );
    expect(snapshot).toBe("partial");
    expect(deltas.join("")).toBe(" rest");
    expect(done).toMatchObject({ done: true, status: "completed" });
  });

  it("fires onDone for terminal frames that carry content (production shape)", async () => {
    // The backend terminal envelope always includes the full content
    // (_terminal_from_row); done must win over the snapshot branch or the
    // stream ends silently with no usage, toast, or cleanup.
    const sse =
      'data: {"conversation_id": "c1", "generation_id": "g1", "message_id": "m1", "status": "running"}\n\n' +
      'data: {"delta": "Hi"}\n\n' +
      'data: {"done": true, "generation_id": "g1", "message_id": "m1", "status": "completed", "content": "Hi"}\n\n';
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode(sse));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream)));
    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onDone: (d) => (done = d),
        onDelta: () => {},
        onError: () => {},
      },
    );
    expect(done).toMatchObject({ done: true, status: "completed", content: "Hi" });
  });

  it("surfaces provider errors", async () => {
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode('data: {"error": "boom"}\n\n'));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream)));
    let err = "";
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onDelta: () => {},
        onDone: () => {},
        onError: (m) => (err = m),
      },
    );
    expect(err).toBe("boom");
  });
});

describe("apiBase host handling (never synthesize hostname:8000)", () => {
  it("uses NEXT_PUBLIC_API_URL on non-localhost hosts", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([])));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("window", { location: { hostname: "app.example.com", protocol: "https:" } });
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "https://api.example.com";
    await listProviders();
    expect(fetchMock).toHaveBeenCalledWith("https://api.example.com/api/v1/providers", expect.anything());
  });

  it("falls back to localhost without adopting the page hostname", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify([])));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("window", { location: { hostname: "app.example.com", protocol: "https:" } });
    delete process.env.BACKEND_URL;
    delete process.env.NEXT_PUBLIC_API_URL;
    await listProviders();
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).not.toContain("app.example.com");
    expect(url).toBe("http://localhost:8000/api/v1/providers");
  });
});

describe("uploadChatAttachment (XHR progress)", () => {
  class FakeXHR {
    static instances: FakeXHR[] = [];
    upload = { onprogress: null as ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    status = 201;
    statusText = "Created";
    responseText = "";
    withCredentials = false;
    method = "";
    url = "";
    headers: Record<string, string> = {};

    constructor() {
      FakeXHR.instances.push(this);
    }

    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }

    setRequestHeader(name: string, value: string) {
      this.headers[name] = value;
    }

    send() {
      setTimeout(() => {
        this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
        this.upload.onprogress?.({ lengthComputable: true, loaded: 100, total: 100 });
        this.responseText = JSON.stringify({
          attachment_id: "att-1",
          filename: "shot.png",
          mime_type: "image/png",
          kind: "image",
          size: 50,
        });
        this.onload?.();
      }, 0);
    }
  }

  afterEach(() => {
    FakeXHR.instances = [];
  });

  it("reports real upload progress and resolves the upload", async () => {
    // Phase 1: uploads ride apiBase (:8000); the legacy gateway env is ignored.
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    process.env.NEXT_PUBLIC_GATEWAY_URL = "http://localhost:8103";
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    const fractions: number[] = [];
    const result = await uploadChatAttachment(
      new File(["x".repeat(50)], "shot.png", { type: "image/png" }),
      "conv-1",
      (f) => fractions.push(f),
    );
    expect(result.attachment_id).toBe("att-1");
    expect(fractions).toEqual([0.5, 1]);
    const xhr = FakeXHR.instances[0];
    expect(xhr.method).toBe("POST");
    expect(xhr.url).toBe("http://localhost:8000/api/v1/chat/attachments");
    delete process.env.NEXT_PUBLIC_GATEWAY_URL;
    expect(xhr.withCredentials).toBe(true);
  });

  it("rejects with the server status on failure", async () => {
    class FailingXHR extends FakeXHR {
      send() {
        setTimeout(() => {
          this.status = 422;
          this.statusText = "Unprocessable Entity";
          this.responseText = '{"detail":"unsupported"}';
          this.onload?.();
        }, 0);
      }
    }
    vi.stubGlobal("XMLHttpRequest", FailingXHR);
    await expect(uploadChatAttachment(new File(["x"], "a.bin"), null)).rejects.toThrow(/422/);
  });
});

describe("lookupRepositoryModel provider_hint", () => {
  // Mirrors the live tie-break: bare lookup("gpt-4o") arbitrates to the
  // azure row; the hinted exact-key path returns the drawer's provider row.
  const azureEntry = {
    model_key: "azure/gpt-4o",
    display_name: "azure/gpt-4o",
    provider: "azure",
    provider_model_id: "gpt-4o",
    description: null,
    context_window: null,
    input_cost: null,
    output_cost: null,
  };
  const openaiEntry = { ...azureEntry, model_key: "openai/gpt-4o", provider: "openai" };

  function stubTieBreakBackend() {
    const fetchMock = vi.fn(async (url: string) => {
      const hint = new URL(url).searchParams.get("provider_hint");
      const entry = hint === "openai" ? openaiEntry : azureEntry;
      return new Response(JSON.stringify({ entry, suggested: {} }));
    });
    vi.stubGlobal("fetch", fetchMock);
    process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
    return fetchMock;
  }

  it("hinted query returns the hinted provider entry", async () => {
    const fetchMock = stubTieBreakBackend();
    const { entry } = await lookupRepositoryModel("gpt-4o", "openai");
    expect(entry.model_key).toBe("openai/gpt-4o");
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toContain("provider_hint=openai");
  });

  it("unhinted behavior unchanged (no provider_hint param, legacy tie-break)", async () => {
    const fetchMock = stubTieBreakBackend();
    const { entry } = await lookupRepositoryModel("gpt-4o");
    expect(entry.model_key).toBe("azure/gpt-4o");
    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).not.toContain("provider_hint");
  });
});

describe("Phase 1: apiBase-only clients (no :8103 gateway)", () => {
  it("upload/content/keys/models all resolve to :8000, ignoring NEXT_PUBLIC_GATEWAY_URL", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify([])));
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    process.env.NEXT_PUBLIC_GATEWAY_URL = "http://localhost:8103";
    try {
      expect(attachmentContentUrl("att-9")).toBe(
        "http://localhost:8000/api/v1/chat/attachments/att-9/content",
      );
      await listChatKeys();
      await listChatKeyModels("key-1");
      await listModels();
      const urls = fetchMock.mock.calls.map((c) => String(c[0]));
      expect(urls).toEqual([
        "http://localhost:8000/api/v1/chat/keys",
        "http://localhost:8000/api/v1/chat/models?key_id=key-1",
        "http://localhost:8000/api/v1/models",
      ]);
      for (const u of urls) expect(u).not.toContain("8103");
    } finally {
      delete process.env.NEXT_PUBLIC_GATEWAY_URL;
    }
  });

  it("streamGeneration refreshes once on 401 then reattaches (reattach path)", async () => {
    let streamCalls = 0;
    const sse = 'data: {"done": true, "generation_id": "g1", "status": "completed"}\n\n';
    const fetchMock = vi.fn(async (url: string) => {
      const u = String(url);
      if (u.endsWith("/api/v1/gateway/stream/g1")) {
        streamCalls += 1;
        if (streamCalls === 1) return new Response("unauthorized", { status: 401 });
        return new Response(
          new ReadableStream({
            start: (c) => {
              c.enqueue(new TextEncoder().encode(sse));
              c.close();
            },
          }),
        );
      }
      if (u.endsWith("/auth/refresh")) return new Response(JSON.stringify({}));
      if (u.endsWith("/auth/me")) return new Response(JSON.stringify({ id: "u-9", email: "n@tollma.ai" }));
      throw new Error(`unexpected fetch ${u}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    let done: unknown = null;
    let err = "";
    await streamGeneration("g1", {
      signal: new AbortController().signal,
      onDelta: () => {},
      onDone: (d) => (done = d),
      onError: (m) => (err = m),
    });
    expect(streamCalls).toBe(2);
    expect(done).toMatchObject({ done: true, generation_id: "g1" });
    expect(err).toBe("");
    const refreshCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/refresh"));
    expect(refreshCalls).toHaveLength(1);
  });

  it("clean EOF without a terminal frame settles via onError (never stuck streaming)", async () => {
    const sse = 'data: {"conversation_id": "c1"}\n\n' + 'data: {"delta": "Hi"}\n\n';
    const stream = new ReadableStream({
      start: (c) => {
        c.enqueue(new TextEncoder().encode(sse));
        c.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream)));
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
    let err = "";
    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onDelta: () => {},
        onDone: (d) => (done = d),
        onError: (m) => (err = m),
      },
    );
    expect(done).toBeNull();
    expect(err).toBe("Stream ended unexpectedly before completion.");
  });
});

describe("unified policy denials", () => {
  it("keeps the 404 oracle and KEY_REQUIRED gate", () => {
    expect(classifyChatKeyProblem(404, { detail: "api key abc not found" })).toBe("key-invalid");
    expect(classifyChatKeyProblem(404, { detail: "conversation abc not found" })).toBeNull();
    expect(classifyChatKeyProblem(422, { error: { code: "VALIDATION_ERROR", message: "KEY_REQUIRED: ..." } })).toBe(
      "key-required",
    );
  });

  it("maps 403/429 reason strings without key fallback", () => {
    const envelope = (message: string) => ({ error: { code: "FORBIDDEN", message } });
    expect(classifyChatKeyProblem(403, envelope("model_not_allowed: model x is not allowed"))).toBe(
      "model-not-allowed",
    );
    expect(classifyChatKeyProblem(403, envelope("budget_exceeded"))).toBe("budget-exceeded");
    expect(classifyChatKeyProblem(403, envelope("daily_budget_exceeded"))).toBe("budget-exceeded");
    expect(classifyChatKeyProblem(403, envelope("budget"))).toBe("budget-exceeded");
    expect(classifyChatKeyProblem(403, envelope("daily_spend"))).toBe("budget-exceeded");
    expect(classifyChatKeyProblem(403, envelope("monthly_spend"))).toBe("budget-exceeded");
    expect(classifyChatKeyProblem(403, envelope("ip_blocked: request blocked by API key IP rules"))).toBe(
      "ip-blocked",
    );
    expect(classifyChatKeyProblem(429, envelope("rpm"))).toBe("rate-limited");
    expect(classifyChatKeyProblem(429, envelope("anything else"))).toBe("rate-limited");
    expect(classifyChatKeyProblem(403, envelope("rate_limited"))).toBe("rate-limited");
    expect(classifyChatKeyProblem(500, envelope("budget_exceeded"))).toBeNull();
  });

  it("writes friendly copy with retry-after and key-console routing", () => {
    expect(policyDenialCopy("budget-exceeded").title).toBe("Budget exhausted");
    expect(policyDenialCopy("budget-exceeded").manageKeys).toBe(true);
    expect(policyDenialCopy("rate-limited", 30).description).toContain("30s");
    expect(policyDenialCopy("rate-limited", null).description).toContain("Wait a moment");
    expect(policyDenialCopy("ip-blocked").manageKeys).toBe(true);
    expect(policyDenialCopy("model-not-allowed").manageKeys).toBe(false);
  });
});
