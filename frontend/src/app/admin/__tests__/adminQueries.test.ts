// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/admin",
}));

import AdminPage from "../page";
import { useAuthStore } from "@/store/auth";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom has no layout scrolling; the page scrolls to the active section on
// every switch (page.tsx:245-247), which is irrelevant to fetch gating.
Element.prototype.scrollIntoView = (() => {}) as unknown as typeof Element.prototype.scrollIntoView;

function endpointOf(url: string): string {
  const path = new URL(url).pathname;
  return path.startsWith("/api/admin/") ? path.slice("/api/admin/".length) : `other:${path}`;
}

function mockAdmin() {
  const calls: string[] = [];
  const fetchMock = vi.fn(async (url: string) => {
    calls.push(endpointOf(String(url)));
    return new Response(JSON.stringify({ detail: "x" }), { status: 500 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function counts(calls: string[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const c of calls) out[c] = (out[c] ?? 0) + 1;
  return out;
}

let root: Root | null = null;

async function renderAdmin() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(QueryClientProvider, { client: qc }, h(AdminPage, null)));
  });
  await act(async () => {});
  return host;
}

function setAdmin() {
  useAuthStore.setState({
    user: { id: "a-1", email: "a@t.test", platform_role: "platform_admin" } as never,
    accessToken: null,
    checked: true,
  });
}

beforeEach(() => {
  window.location.hash = "";
  setAdmin();
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  window.location.hash = "";
  useAuthStore.setState({ user: null, accessToken: null, checked: true });
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("admin query gating (FE-08)", () => {
  it("mounts the default section with a single dashboard fetch", async () => {
    const calls = mockAdmin();
    await renderAdmin();
    await vi.waitFor(() => expect(counts(calls).dashboard).toBe(1));
    expect(calls).toHaveLength(1);
  });

  it("mounts a hash section with dashboard plus that section only", async () => {
    window.location.hash = "#tokens";
    const calls = mockAdmin();
    await renderAdmin();
    await vi.waitFor(() => expect(counts(calls).dashboard).toBe(1));
    await vi.waitFor(() => expect(counts(calls).tokens).toBe(1));
    expect(counts(calls).usage ?? 0).toBe(0);
    expect(calls).toHaveLength(2);
  });

  it("fetches the section on hash navigation", async () => {
    const calls = mockAdmin();
    await renderAdmin();
    await vi.waitFor(() => expect(counts(calls).dashboard).toBe(1));
    expect(counts(calls).costs ?? 0).toBe(0);
    act(() => {
      window.location.hash = "#costs";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await vi.waitFor(() => expect(counts(calls).costs).toBe(1));
  });

  it("keeps the health query key stable across preset changes", async () => {
    window.location.hash = "#health";
    const calls = mockAdmin();
    const host = await renderAdmin();
    await vi.waitFor(() => expect(counts(calls).health).toBe(1));
    act(() => {
      (host.querySelector('[data-testid="admin-range-last_30d"]') as HTMLElement).click();
    });
    // Dashboard is param-scoped and refetches; health ignores params (key
    // ["admin","health"]) so the cached result is reused without refetch.
    await vi.waitFor(() => expect(counts(calls).dashboard).toBe(2));
    expect(counts(calls).health).toBe(1);
  });

  it("issues zero fetches for non-admins and shows the forbidden state", async () => {
    useAuthStore.setState({
      user: { id: "u-1", email: "u@t.test", platform_role: "user" } as never,
      accessToken: null,
      checked: true,
    });
    const calls = mockAdmin();
    const host = await renderAdmin();
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="admin-forbidden"]')).not.toBeNull();
    });
    expect(calls).toHaveLength(0);
  });
});
