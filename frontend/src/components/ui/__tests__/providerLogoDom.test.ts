// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ProviderLogo, localLogoForUrl } from "../ProviderLogo";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderLogo(props: Record<string, unknown>) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(ProviderLogo, props as never));
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 ProviderLogo localLogoForUrl", () => {
  it("maps vendored models.dev slugs and rejects others", () => {
    expect(localLogoForUrl("https://models.dev/logos/anthropic.svg")).toBe("/providers/anthropic.svg");
    expect(localLogoForUrl("https://models.dev/logos/google.svg")).toBe("/providers/gemini.svg");
    expect(localLogoForUrl("https://models.dev/logos/openai.svg")).toBeNull();
    expect(localLogoForUrl("https://example.com/logo.svg")).toBeNull();
    expect(localLogoForUrl(null)).toBeNull();
    expect(localLogoForUrl(undefined)).toBeNull();
  });
});

describe("FE-16 ProviderLogo fallback chain", () => {
  it("prefers the vendored local mark over the remote URL", () => {
    const scope = renderLogo({ logoUrl: "https://models.dev/logos/anthropic.svg", name: "Anthropic" });
    const img = scope.querySelector("img")!;
    expect(img.getAttribute("src")).toBe("/providers/anthropic.svg");
    expect(img.getAttribute("alt")).toBe("Anthropic logo");
  });

  it("renders a non-vendored remote URL directly", () => {
    const scope = renderLogo({ logoUrl: "https://example.com/acme-logo.svg", name: "Acme" });
    expect(scope.querySelector("img")!.getAttribute("src")).toBe("https://example.com/acme-logo.svg");
  });

  it("shows the generic icon with an accessible name when there is no logo", () => {
    const scope = renderLogo({ logoUrl: null, name: "Acme" });
    expect(scope.querySelector("img")).toBeNull();
    const fallback = scope.querySelector('[role="img"]')!;
    expect(fallback.getAttribute("aria-label")).toBe("Acme logo unavailable, showing generic provider icon");
  });

  it("exhausts the candidate chain on image error and falls back to the icon", () => {
    const scope = renderLogo({ logoUrl: "https://example.com/broken.svg", name: "Acme" });
    const img = scope.querySelector("img")!;
    act(() => {
      img.dispatchEvent(new Event("error", { bubbles: true }));
    });
    expect(scope.querySelector("img")).toBeNull();
    expect(scope.querySelector('[role="img"]')!.getAttribute("aria-label")).toContain("Acme logo unavailable");
  });
});
