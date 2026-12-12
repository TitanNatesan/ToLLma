// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

vi.mock("@/services/api", () => {
  class ApiError extends Error {
    public retryAfterSeconds: number | null;
    constructor(
      public status: number,
      public statusText: string,
      public data: unknown,
      message: string,
      retryAfterSeconds?: number | null,
    ) {
      super(message);
      this.name = "ApiError";
      this.retryAfterSeconds = retryAfterSeconds ?? null;
    }
  }
  return { ApiError, resendVerificationEmail: vi.fn() };
});

vi.mock("@/lib/errors", () => ({ toastApiError: vi.fn() }));

import { VerificationBanner } from "../VerificationBanner";
import { ApiError, resendVerificationEmail } from "@/services/api";
import { useAuthStore } from "@/store/auth";
import type { User } from "@/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function userWith(emailVerified: boolean): User {
  return {
    id: "u-1",
    email: "u@test.com",
    full_name: null,
    email_verified: emailVerified,
    platform_role: "user",
    auth_provider: "EMAIL",
    provider: "local",
    avatar_url: null,
    created_at: "2026-01-01T00:00:00Z",
  };
}

function renderBanner() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(VerificationBanner, {}));
  });
  return host;
}

function resendButton(scope: HTMLElement): HTMLButtonElement {
  return scope.querySelector('[data-testid="verification-resend"]') as HTMLButtonElement;
}

beforeEach(() => {
  vi.mocked(resendVerificationEmail).mockReset();
  useAuthStore.setState({ user: null });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  useAuthStore.setState({ user: null });
  vi.unstubAllGlobals();
});

describe("FE-16 VerificationBanner gating", () => {
  it("renders nothing for signed-out and verified users", () => {
    useAuthStore.setState({ user: null });
    expect(renderBanner().querySelector('[data-testid="verification-banner"]')).toBeNull();
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    useAuthStore.setState({ user: userWith(true) });
    expect(renderBanner().querySelector('[data-testid="verification-banner"]')).toBeNull();
  });

  it("prompts unverified users with a resend action", () => {
    useAuthStore.setState({ user: userWith(false) });
    const scope = renderBanner();
    const banner = scope.querySelector('[data-testid="verification-banner"]')!;
    expect(banner.getAttribute("role")).toBe("status");
    expect(banner.textContent).toContain("Please verify your email to unlock all features.");
    expect(resendButton(scope).textContent).toBe("Resend verification email");
    expect(resendButton(scope).disabled).toBe(false);
  });
});

describe("FE-16 VerificationBanner resend", () => {
  it("shows the sent confirmation after a successful resend", async () => {
    vi.mocked(resendVerificationEmail).mockResolvedValue({ sent: true, cooldown_seconds: 0 });
    useAuthStore.setState({ user: userWith(false) });
    const scope = renderBanner();
    await act(async () => {
      resendButton(scope).click();
    });
    expect(resendVerificationEmail).toHaveBeenCalledTimes(1);
    expect(scope.querySelector('[data-testid="verification-sent"]')!.textContent).toContain(
      "Verification email sent",
    );
    expect(resendButton(scope).textContent).toBe("Resend email");
  });

  it("enters a formatted cooldown instead of erroring on a 429", async () => {
    vi.mocked(resendVerificationEmail).mockRejectedValue(
      new ApiError(429, "Too Many Requests", { cooldown_seconds: 90 }, "rate limited"),
    );
    useAuthStore.setState({ user: userWith(false) });
    const scope = renderBanner();
    await act(async () => {
      resendButton(scope).click();
    });
    expect(scope.querySelector('[data-testid="verification-countdown"]')!.textContent).toContain(
      "You can request another email in 1:30.",
    );
    expect(resendButton(scope).disabled).toBe(true);
    expect(resendButton(scope).textContent).toBe("Resend in 1:30");
  });
});
