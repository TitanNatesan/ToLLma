// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  signupWithAge: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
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

vi.mock("next/image", async () => {
  const { createElement } = await import("react");
  return {
    default: (props: { alt?: string; src?: string; width?: number; height?: number; className?: string }) =>
      createElement("img", props),
  };
});

vi.mock("@/services/api", () => {
  class ApiError extends Error {
    constructor(
      public status: number,
      public statusText: string,
      public data: unknown,
      message: string,
    ) {
      super(message);
      this.name = "ApiError";
    }
  }
  return {
    ApiError,
    googleLoginUrl: () => "http://localhost/login/google",
    login: vi.fn(),
  };
});

vi.mock("@/services/trust", () => ({
  signupWithAge: mocks.signupWithAge,
}));

vi.mock("@/lib/notify", () => ({
  toast: {
    success: mocks.toastSuccess,
    error: mocks.toastError,
    warning: vi.fn(),
    info: vi.fn(),
    loading: vi.fn(),
    promise: vi.fn(),
    dismiss: vi.fn(),
  },
}));

vi.mock("@/lib/errors", () => ({
  parseApiError: (e: unknown) => ({ message: e instanceof Error ? e.message : "error" }),
}));

import { AuthCard } from "../AuthCard";
import { useAuthStore } from "@/store/auth";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const GENERIC_MESSAGE =
  "Check your email — if that address can be registered, we've sent a verification link.";

let root: Root | null = null;

function setInputValue(selector: string, value: string) {
  const input = document.querySelector<HTMLInputElement>(selector)!;
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function submitSignup() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(AuthCard, { initialMode: "signup" }));
  });
  await act(async () => {});

  setInputValue('[data-testid="signup-name"]', "Ada Lovelace");
  setInputValue('[data-testid="signup-email"]', "ada@example.com");
  setInputValue('[data-testid="signup-password"]', "supersecret123");

  const checkbox = document.querySelector<HTMLInputElement>('[data-testid="signup-age-confirm"]')!;
  act(() => {
    checkbox.click();
  });

  const form = document.querySelector<HTMLFormElement>('[data-testid="signup-page"] form')!;
  await act(async () => {
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await Promise.resolve();
  });
  await act(async () => {});
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  window.history.replaceState(null, "", "/signup");
  useAuthStore.setState({ user: null });
  mocks.signupWithAge.mockResolvedValue({
    accepted: true,
    verification_sent: true,
    message: GENERIC_MESSAGE,
  });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe("AuthCard generic signup acceptance (DEF-QA-07)", () => {
  it("shows the generic message and routes to /login without setting a user", async () => {
    const setUserSpy = vi.fn();
    const originalSetUser = useAuthStore.getState().setUser;
    useAuthStore.setState({ setUser: setUserSpy });

    try {
      await submitSignup();

      expect(mocks.signupWithAge).toHaveBeenCalledWith(
        "ada@example.com",
        "supersecret123",
        "Ada Lovelace",
        true,
      );
      await vi.waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/login"));
      expect(mocks.toastSuccess).toHaveBeenCalledWith(GENERIC_MESSAGE);
      expect(setUserSpy).not.toHaveBeenCalled();
      expect(useAuthStore.getState().user).toBeNull();
      expect(document.body.querySelector('[data-testid="login-page"]')).not.toBeNull();
    } finally {
      useAuthStore.setState({ setUser: originalSetUser });
    }
  });

  it("preserves the invite token when routing to login", async () => {
    sessionStorage.setItem("tollma_invite_token", "invite-token-123");

    await submitSignup();

    await vi.waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith("/login?invite=invite-token-123"),
    );
    expect(mocks.toastSuccess).toHaveBeenCalledWith(GENERIC_MESSAGE);
  });
});
