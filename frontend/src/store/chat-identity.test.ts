import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useChatKeyStore } from "@/app/components/chat/chatKeyStore";
import { getQueryClient } from "@/lib/query";
import { useAuthStore } from "@/store/auth";
import { useChatStore } from "@/store/chat";

function user(id: string) {
  return { id, email: `${id}@tollma.ai` } as never;
}

describe("owner-stamped chat persistence + identity-change reset (FE-01)", () => {
  const store: Record<string, string> = {};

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

  const mockSessionStorage = {
    getItem: (_key: string): string | null => null,
    setItem: (_key: string, _val: string) => {},
    removeItem: (_key: string) => {},
    clear: () => {},
  };

  beforeEach(() => {
    for (const k of Object.keys(store)) delete store[k];
    vi.stubGlobal("window", {});
    vi.stubGlobal("localStorage", mockLocalStorage);
    vi.stubGlobal("sessionStorage", mockSessionStorage);
    vi.stubGlobal("document", {
      cookie: "",
      documentElement: {
        classList: { toggle: () => {}, remove: () => {}, add: () => {} },
        style: { setProperty: (_k: string, _v: string) => {} },
      },
    });
    useAuthStore.setState({ user: null, accessToken: null, checked: true });
    useChatStore.setState({ ...useChatStore.getInitialState(), ownerId: null }, true);
    useChatKeyStore.setState(useChatKeyStore.getInitialState(), true);
    getQueryClient().clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("stamps the owner on first login and keeps the draft on same-user setUser", () => {
    useAuthStore.getState().setUser(user("u-a"));
    expect(useChatStore.getState().ownerId).toBe("u-a");

    useChatStore.getState().setDraft("hello draft");
    useAuthStore.getState().setUser(user("u-a"));

    expect(useChatStore.getState().ownerId).toBe("u-a");
    expect(useChatStore.getState().draft).toBe("hello draft");
  });

  it("keeps the persisted draft across a reload-style setUser for the same owner", () => {
    useAuthStore.getState().setUser(user("u-a"));
    useChatStore.getState().setDraft("reload me");

    // Reload: in-memory user is gone but the persisted owner stamp survives.
    useAuthStore.setState({ user: null });
    useAuthStore.getState().setUser(user("u-a"));

    expect(useChatStore.getState().ownerId).toBe("u-a");
    expect(useChatStore.getState().draft).toBe("reload me");
  });

  it("resets persisted chat state and restamps the owner on account switch", () => {
    useAuthStore.getState().setUser(user("u-a"));
    useChatStore.getState().setDraft("a's draft");
    useChatStore.getState().setConversation("conv-a");

    useAuthStore.getState().setUser(user("u-b"));

    const chat = useChatStore.getState();
    expect(chat.ownerId).toBe("u-b");
    expect(chat.draft).toBe("");
    expect(chat.activeConversationId).toBeNull();
  });

  it("clears the query cache and chat-key selection on identity change only", () => {
    useAuthStore.getState().setUser(user("u-a"));
    useChatKeyStore.getState().setKey("key-1");
    getQueryClient().setQueryData(["probe"], { v: 1 });

    // Same user: cache and key selection survive.
    useAuthStore.getState().setUser(user("u-a"));
    expect(getQueryClient().getQueryData(["probe"])).toEqual({ v: 1 });
    expect(useChatKeyStore.getState().keyId).toBe("key-1");

    // Account switch: both are cleared.
    useAuthStore.getState().setUser(user("u-b"));
    expect(getQueryClient().getQueryData(["probe"])).toBeUndefined();
    expect(useChatKeyStore.getState().keyId).toBeNull();
  });

  it("wipes chat state on logout", () => {
    useAuthStore.getState().setUser(user("u-a"));
    useChatStore.getState().setDraft("bye");

    useAuthStore.getState().setUser(null);

    const chat = useChatStore.getState();
    expect(chat.ownerId).toBeNull();
    expect(chat.draft).toBe("");
  });
});
