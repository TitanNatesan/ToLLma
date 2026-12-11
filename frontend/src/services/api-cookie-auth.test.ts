import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useChatKeyStore } from "@/app/components/chat/chatKeyStore";
import { getQueryClient } from "@/lib/query";
import {
  exportConversations,
  getCurrentUser,
  listProviders,
  login,
  logout,
  refreshAccessToken,
  streamChat,
  uploadChatAttachment,
} from "@/services/api";
import { hasSessionCookie, useAuthStore } from "@/store/auth";
import { useChatStore } from "@/store/chat";

const originalBackendUrl = process.env.BACKEND_URL;
const originalApiUrl = process.env.NEXT_PUBLIC_API_URL;

function authHeaderOf(init?: RequestInit): string | null {
  const h = init?.headers;
  if (h instanceof Headers) return h.get("authorization");
  if (h && typeof h === "object") {
    const key = Object.keys(h).find((k) => k.toLowerCase() === "authorization");
    return key ? (h as Record<string, string>)[key] : null;
  }
  return null;
}

describe("cookie-only auth (FE-02, httpOnly-only)", () => {
  const store: Record<string, string> = {};
  let docCookie = "";
  let lastAnchor: { href: string; download: string; clicked: boolean } | null = null;

  const mockLocalStorage = {
    getItem: (key: string): string | null => store[key] ?? null,
    setItem: (key: string, val: string) => {
      store[key] = val;
    },
    removeItem: (key: string) => {
      delete store[key];
    },
    clear: () => {
      for (const k of Object.keys(store)) delete store[k];
    },
    key: (i: number) => Object.keys(store)[i] ?? null,
    get length() {
      return Object.keys(store).length;
    },
  };

  beforeEach(() => {
    for (const k of Object.keys(store)) delete store[k];
    docCookie = "";
    lastAnchor = null;
    vi.stubGlobal("window", {});
    vi.stubGlobal("localStorage", mockLocalStorage);
    vi.stubGlobal("sessionStorage", {
      getItem: (_key: string): string | null => null,
      setItem: (_key: string, _val: string) => {},
      removeItem: (_key: string) => {},
      clear: () => {},
    });
    const anchor = {
      href: "",
      download: "",
      clicked: false,
      click() {
        this.clicked = true;
      },
      remove() {},
    };
    lastAnchor = anchor;
    vi.stubGlobal("document", {
      get cookie() {
        return docCookie;
      },
      set cookie(v: string) {
        docCookie = v;
      },
      documentElement: {
        classList: { toggle: () => {}, remove: () => {}, add: () => {} },
        style: { setProperty: (_k: string, _v: string) => {} },
      },
      createElement: () => anchor,
      body: { appendChild: (_a: unknown) => {} },
    });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock");
    vi.spyOn(URL, "revokeObjectURL").mockReturnValue(undefined);
    delete process.env.BACKEND_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://api:8000";
    useAuthStore.setState({ user: null, accessToken: null, checked: true });
    useChatStore.setState({ ...useChatStore.getInitialState(), ownerId: null }, true);
    useChatKeyStore.setState(useChatKeyStore.getInitialState(), true);
    getQueryClient().clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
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

  it("login with access_token in body never touches localStorage; next request is headerless", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).endsWith("/auth/login")) {
        return new Response(
          JSON.stringify({ user: { id: "u-1", email: "u@tollma.ai" }, access_token: "body-token" }),
        );
      }
      if (String(url).endsWith("/auth/me")) {
        return new Response(JSON.stringify({ id: "u-1", email: "u@tollma.ai" }));
      }
      throw new Error(`unexpected fetch ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await login("u@tollma.ai", "Password123");
    expect(res.user.id).toBe("u-1");
    expect(mockLocalStorage.getItem("tollma_access_token")).toBeNull();
    expect("tollma_access_token" in store).toBe(false);

    await getCurrentUser();
    const [, init] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(authHeaderOf(init)).toBeNull();
    expect(init.credentials).toBe("include");
  });

  it("refresh ignores a body token, rotates via cookie: ok, identity resync, stored nothing", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), init });
      if (String(url).endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ access_token: "body-x" }));
      }
      if (String(url).endsWith("/auth/me")) {
        return new Response(JSON.stringify({ id: "u-9", email: "n@tollma.ai" }));
      }
      throw new Error(`unexpected fetch ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await refreshAccessToken();
    expect(result).toEqual({ ok: true, token: null });

    const refreshCall = calls.find((c) => c.url.endsWith("/auth/refresh"))!;
    expect(refreshCall.init?.body).toBe("{}");
    expect(authHeaderOf(refreshCall.init)).toBeNull();
    expect(refreshCall.init?.credentials).toBe("include");

    expect(useAuthStore.getState().user?.id).toBe("u-9");
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(mockLocalStorage.getItem("tollma_access_token")).toBeNull();
    expect("tollma_access_token" in store).toBe(false);
  });

  it("401 triggers one headerless refresh-and-retry", async () => {
    let providerCalls = 0;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      if (u.endsWith("/api/v1/providers")) {
        providerCalls += 1;
        if (providerCalls === 1) return new Response("unauthorized", { status: 401 });
        return new Response(JSON.stringify([]));
      }
      if (u.endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ access_token: "body-x" }));
      }
      if (u.endsWith("/auth/me")) {
        return new Response(JSON.stringify({ id: "u-9", email: "n@tollma.ai" }));
      }
      throw new Error(`unexpected fetch ${u}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    expect(await listProviders()).toEqual([]);
    const retries = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/providers"));
    expect(retries).toHaveLength(2);
    for (const [, init] of retries as Array<[string, RequestInit]>) {
      expect(authHeaderOf(init)).toBeNull();
      expect(init.credentials).toBe("include");
    }
  });

  it("postStream sends zero-Authorization requests", async () => {
    const sse = 'data: {"done": true}\n\n';
    const fetchMock = vi.fn(
      async () =>
        new Response(
          new ReadableStream({
            start: (c) => {
              c.enqueue(new TextEncoder().encode(sse));
              c.close();
            },
          }),
        ),
    );
    vi.stubGlobal("fetch", fetchMock);

    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onDelta: () => {},
        onDone: (d) => (done = d),
        onError: () => {},
      },
    );
    expect(done).toMatchObject({ done: true });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(authHeaderOf(init)).toBeNull();
    expect(init?.credentials).toBe("include");
  });

  it("stream 401 triggers one headerless refresh-and-retry", async () => {
    let streamCalls = 0;
    const sse = 'data: {"done": true}\n\n';
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      if (u.endsWith("/api/v1/gateway/stream")) {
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
      if (u.endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ access_token: "body-x" }));
      }
      if (u.endsWith("/auth/me")) {
        return new Response(JSON.stringify({ id: "u-9", email: "n@tollma.ai" }));
      }
      throw new Error(`unexpected fetch ${u}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    let done: unknown = null;
    await streamChat(
      { provider_id: "p", model_id: "m", message: "hi" },
      {
        signal: new AbortController().signal,
        onDelta: () => {},
        onDone: (d) => (done = d),
        onError: () => {},
      },
    );
    expect(done).toMatchObject({ done: true });
    const retries = fetchMock.mock.calls.filter(([u]) =>
      String(u).endsWith("/api/v1/gateway/stream"),
    );
    expect(retries).toHaveLength(2);
    for (const [, init] of retries as unknown as Array<[string, RequestInit]>) {
      expect(authHeaderOf(init)).toBeNull();
      expect(init.credentials).toBe("include");
    }
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(mockLocalStorage.getItem("tollma_access_token")).toBeNull();
  });

  it("uploadChatAttachment sets no Authorization header (cookies via withCredentials)", async () => {
    class HeaderCapturingXHR {
      static last: HeaderCapturingXHR | null = null;
      headers: Record<string, string> = {};
      withCredentials = false;
      status = 200;
      statusText = "OK";
      responseText = "";
      upload: Record<string, unknown> = {};
      onload: (() => void) | null = null;
      constructor() {
        HeaderCapturingXHR.last = this;
      }
      open(_method: string, _url: string) {}
      setRequestHeader(name: string, value: string) {
        this.headers[name.toLowerCase()] = value;
      }
      send() {
        this.responseText = JSON.stringify({
          attachment_id: "att-1",
          filename: "a.png",
          mime_type: "image/png",
          kind: "image",
          size: 1,
        });
        setTimeout(() => this.onload?.(), 0);
      }
    }
    vi.stubGlobal("XMLHttpRequest", HeaderCapturingXHR);

    const res = await uploadChatAttachment(new File(["x"], "a.png", { type: "image/png" }), null);
    expect(res.attachment_id).toBe("att-1");
    const xhr = HeaderCapturingXHR.last!;
    expect(xhr.withCredentials).toBe(true);
    expect(Object.keys(xhr.headers)).toHaveLength(0);
  });

  it("export download issues a headerless cookie request", async () => {
    const fetchMock = vi.fn(
      async () => new Response(new Blob(["a,b"]), { headers: { "content-type": "text/csv" } }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await exportConversations({ format: "md" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(String(url)).toContain("/api/v1/exports/conversations");
    expect(authHeaderOf(init)).toBeNull();
    expect(init?.credentials).toBe("include");
    expect(lastAnchor?.clicked).toBe(true);
  });

  it("logout clears the marker and sweeps a pre-seeded legacy token", async () => {
    mockLocalStorage.setItem("tollma_access_token", "legacy-token");
    useAuthStore.setState({
      user: { id: "u-1", email: "u@tollma.ai" } as never,
      accessToken: "mem",
      checked: true,
    });
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ status: "ok" })));
    vi.stubGlobal("fetch", fetchMock);

    expect(await logout()).toEqual({ status: "ok" });
    expect(mockLocalStorage.getItem("tollma_access_token")).toBeNull();
    expect(useAuthStore.getState().user).toBeNull();
    expect(useAuthStore.getState().accessToken).toBeNull();
    expect(docCookie).toBe("tollma_session=; path=/; max-age=0");
    expect(hasSessionCookie()).toBe(false);
  });
});
