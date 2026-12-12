// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { OfflineBanner } from "../OfflineBanner";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function setOnline(value: boolean) {
  Object.defineProperty(window.navigator, "onLine", {
    value,
    configurable: true,
  });
}

function renderBanner() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(OfflineBanner, {}));
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  setOnline(true);
  vi.unstubAllGlobals();
});

describe("FE-16 OfflineBanner", () => {
  it("renders nothing while online", () => {
    setOnline(true);
    const scope = renderBanner();
    expect(scope.querySelector('[data-testid="offline-banner"]')).toBeNull();
    expect(scope.textContent).toBe("");
  });

  it("renders the alert with sync copy while offline", () => {
    setOnline(false);
    const scope = renderBanner();
    const banner = scope.querySelector('[data-testid="offline-banner"]')!;
    expect(banner.getAttribute("role")).toBe("alert");
    expect(banner.textContent).toContain("You're offline");
    expect(banner.textContent).toContain("can't sync until you reconnect");
  });

  it("disappears when the browser comes back online", () => {
    setOnline(false);
    const scope = renderBanner();
    expect(scope.querySelector('[data-testid="offline-banner"]')).not.toBeNull();
    setOnline(true);
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(scope.querySelector('[data-testid="offline-banner"]')).toBeNull();
  });
});
