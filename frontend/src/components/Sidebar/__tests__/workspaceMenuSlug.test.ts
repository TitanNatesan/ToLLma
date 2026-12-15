// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

const mocks = vi.hoisted(() => ({
  orgs: [
    { id: "org-1", name: "Acme", slug: "acme-a1b2c3", is_root: false },
    { id: "org-2", name: "Acme", slug: "acme-d4e5f6", is_root: false },
  ],
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/",
}));

vi.mock("next/link", async () => {
  const { createElement } = await import("react");
  return {
    default: ({
      href,
      children,
      ...rest
    }: {
      href: string;
      children?: unknown;
      [key: string]: unknown;
    }) => createElement("a", { href, ...rest }, children as never),
  };
});

vi.mock("@/hooks/useOrgs", () => ({
  useOrgs: () => ({
    data: mocks.orgs,
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
}));

vi.mock("@/components/ui", async () => {
  const { createElement } = await import("react");
  return {
    DropdownMenuItem: ({
      children,
      onSelect: _onSelect,
      asChild: _asChild,
      ...props
    }: {
      children?: unknown;
      onSelect?: () => void;
      asChild?: boolean;
      [key: string]: unknown;
    }) => createElement("div", props, children as never),
    DropdownMenuSeparator: () => createElement("div"),
  };
});

import { WorkspaceMenuContent } from "../WorkspaceMenu";
import { useOrgStore } from "@/store/org";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

beforeEach(() => {
  useOrgStore.setState({ context: { type: "personal" } });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("WorkspaceMenu duplicate org names (DEF-QA-06)", () => {
  it("renders the unique slug for each org item so duplicate names are distinguishable", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => {
      root!.render(h(WorkspaceMenuContent, null));
    });

    const first = document.body.querySelector('[data-testid="workspace-menu-org-acme-a1b2c3"]');
    const second = document.body.querySelector('[data-testid="workspace-menu-org-acme-d4e5f6"]');
    expect(first).not.toBeNull();
    expect(second).not.toBeNull();
    expect(first!.textContent).toContain("Acme");
    expect(first!.textContent).toContain("/acme-a1b2c3");
    expect(second!.textContent).toContain("Acme");
    expect(second!.textContent).toContain("/acme-d4e5f6");
    expect(first!.textContent).not.toEqual(second!.textContent);
  });
});
