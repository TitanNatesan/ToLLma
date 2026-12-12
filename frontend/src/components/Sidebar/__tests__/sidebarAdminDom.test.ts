// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ADMIN_SECTION_IDS, ADMIN_SECTIONS, SidebarAdmin, type AdminSectionId } from "../SidebarAdmin";
import { useAuthStore } from "@/store/auth";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderAdmin(activeId: AdminSectionId) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(SidebarAdmin, { activeId }));
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  useAuthStore.setState({ user: null });
  window.history.pushState(null, "", "/");
});

const EXPECTED_IDS = [
  "overview",
  "usage",
  "costs",
  "tokens",
  "providers",
  "catalog",
  "models",
  "users",
  "api-keys",
  "media",
  "cache",
  "errors",
  "health",
];

describe("FE-16 SidebarAdmin", () => {
  it("renders every admin section in order with /admin#<id> hrefs and labels", () => {
    const scope = renderAdmin("overview");
    const section = scope.querySelector('[data-testid="sidebar-admin"]')!;
    expect(section).not.toBeNull();
    expect(section.getAttribute("aria-label")).toBe("Admin navigation");
    expect(scope.textContent).toContain("Admin Navigation");
    const links = [...scope.querySelectorAll('[data-testid="sidebar-admin-sections"] a')];
    expect(links.map((a) => a.getAttribute("href"))).toEqual(EXPECTED_IDS.map((id) => `/admin#${id}`));
    for (const id of EXPECTED_IDS) {
      const link = scope.querySelector(`[data-testid="sidebar-admin-${id}"]`)!;
      expect(link).not.toBeNull();
      const def = ADMIN_SECTIONS.find((s) => s.id === id)!;
      expect(link.textContent).toContain(def.label);
    }
    expect(ADMIN_SECTION_IDS).toEqual(EXPECTED_IDS);
  });

  it("marks only the active section with aria-current and the active styling", () => {
    const scope = renderAdmin("costs");
    const active = scope.querySelector('[data-testid="sidebar-admin-costs"]')!;
    expect(active.getAttribute("aria-current")).toBe("page");
    expect(active.className).toContain("bg-zinc-900");
    const inactive = scope.querySelector('[data-testid="sidebar-admin-usage"]')!;
    expect(inactive.getAttribute("aria-current")).toBeNull();
    expect(inactive.className).not.toContain("bg-zinc-900");
  });

  it("drives the URL hash on click and is a no-op scroll for the already-active hash", () => {
    const scope = renderAdmin("overview");
    act(() => {
      scope.querySelector<HTMLAnchorElement>('[data-testid="sidebar-admin-usage"]')!.click();
    });
    expect(window.location.hash).toBe("#usage");
    // Re-clicking the active section with its hash already set goes through
    // the scrollIntoView branch (SidebarAdmin.tsx:64-65) and keeps the hash.
    act(() => {
      scope.querySelector<HTMLAnchorElement>('[data-testid="sidebar-admin-overview"]')!.click();
    });
    window.history.pushState(null, "", "/admin#overview");
    act(() => {
      scope.querySelector<HTMLAnchorElement>('[data-testid="sidebar-admin-overview"]')!.click();
    });
    expect(window.location.hash).toBe("#overview");
  });

  it("is pure-props: it renders regardless of auth state (no non-admin hiding inside the component)", () => {
    // SidebarAdmin takes only activeId (SidebarAdmin.tsx:72); admin gating
    // lives in its caller, so a null user must not hide the nav here.
    useAuthStore.setState({ user: null });
    const scope = renderAdmin("health");
    expect(scope.querySelector('[data-testid="sidebar-admin-health"]')!.textContent).toContain("Health");
  });
});
