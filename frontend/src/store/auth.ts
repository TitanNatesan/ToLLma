"use client";

import { create } from "zustand";
import { useChatKeyStore } from "@/app/components/chat/chatKeyStore";
import { getQueryClient } from "@/lib/query";
import { useChatStore } from "@/store/chat";
import { useGlassStore } from "@/store/glass";
import { SESSION_COOKIE, SESSION_COOKIE_VALUE } from "@/lib/public-paths";
import type { User } from "@/types";

/**
 * Cookie-only session (FE-02): the access/refresh pair lives in httpOnly
 * cookies and rides `credentials: "include"` on every fetch. No session
 * token is kept in JS-readable storage — the readable presence marker
 * (`tollma_session=1`, non-HttpOnly by design per BE-17 R2) is the only
 * client-visible signal. A legacy `tollma_access_token` left in an existing
 * browser is inert (never read) and swept by `clearAuthAndCredentialCache`
 * on logout/reset/session-gate via the `tollma*` prefix sweep below.
 */

/** Cookie-only auth: always null. Kept so existing service imports compile. */
export function getAccessToken(): string | null {
  return null;
}

/**
 * Cookie-only auth: no-op. Kept so existing callers compile; legacy stored
 * tokens are purged by `clearAuthAndCredentialCache`, never re-written.
 */
export function setStoredAccessToken(_token: string | null): void {
  // Intentionally empty: session tokens must never touch JS-readable storage.
}

export function clearAuthAndCredentialCache(): void {
  if (typeof window === "undefined") return;
  try {
    // Explicitly delete provider credentials and wizard drafts.
    localStorage.removeItem("tollma-wizard-draft");
    localStorage.removeItem("tollma_provider_draft");

    // Clear any other auth tokens and provider credentials from localStorage
    // (preserving UI preferences: theme, accent palette, chat settings).
    // The legacy session-token key matches the `tollma*` prefix and is swept
    // here too — it is never written anymore.
    const KEEP = ["theme", "tollma-accent", "tollma-accent-vars", "tollma-animations", "tollma-settings"];
    const keysToRemove: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (
        key &&
        !KEEP.includes(key) &&
        (key.startsWith("tollma") ||
          key.includes("token") ||
          key.includes("cred") ||
          key.includes("provider") ||
          key.includes("draft"))
      ) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      localStorage.removeItem(key);
    }
  } catch {
    // storage unavailable
  }
  try {
    // Wizard drafts (session-scoped creds) and the pending invite token live
    // in sessionStorage.
    sessionStorage.removeItem("tollma-wizard-draft");
    sessionStorage.removeItem("tollma_invite_token");
  } catch {
    // storage unavailable
  }
}

interface AuthState {
  user: User | null;
  /** Last session token, memory-only: never persisted, never sent (cookies carry the session). */
  accessToken: string | null;
  checked: boolean; // session bootstrap finished
  setUser: (user: User | null) => void;
  setAccessToken: (token: string | null) => void;
  setChecked: () => void;
  reset: () => void;
}

export const useAuthStore = create<AuthState>()((set, get) => ({
  user: null,
  accessToken: null,
  checked: false,
  setUser: (user) => {
    const prevId = get().user?.id ?? null;
    const nextId = user?.id ?? null;
    const identityChanged = prevId !== nextId;
    if (identityChanged) {
      // Identity change (login, logout, account switch): cached queries are
      // user-scoped and must never survive it.
      getQueryClient().clear();
    }
    // Persisted chat state carries its owner id: after a reload the in-memory
    // prev id is null, so the stamp is the only way to detect an account
    // switch. Keep the draft when the stamp matches (same-user reload).
    const chatOwner = useChatStore.getState().ownerId;
    if (nextId === null || (chatOwner !== null && chatOwner !== nextId)) {
      useChatStore.setState({ ...useChatStore.getInitialState(), ownerId: nextId }, true);
    } else if (chatOwner !== nextId) {
      useChatStore.setState({ ownerId: nextId });
    }
    if (identityChanged) {
      // Selected chat key is user-scoped too: reset so B's requests can never
      // be attributed to A's key.
      useChatKeyStore.setState(useChatKeyStore.getInitialState(), true);
    }
    set({ user });
    // Per-user theme scoping: switching accounts restores that user's glass
    // config (or defaults); logout clears back to defaults.
    useGlassStore.getState().setUser(nextId);
  },
  setAccessToken: (accessToken) => {
    set({ accessToken });
  },
  setChecked: () => set({ checked: true }),
  reset: () => {
    clearAuthAndCredentialCache();
    if (typeof document !== "undefined") {
      document.cookie = `${SESSION_COOKIE}=; path=/; max-age=0`;
    }
    set({ user: null, accessToken: null, checked: true });
    useGlassStore.getState().setUser(null);
    getQueryClient().clear();
    useChatStore.setState(useChatStore.getInitialState(), true);
    useChatKeyStore.setState(useChatKeyStore.getInitialState(), true);
  },
}));

export function hasSessionCookie(): boolean {
  if (typeof document === "undefined") return false;
  return document.cookie.split(";").some((c) => {
    const [name, value] = c.trim().split("=");
    return name === SESSION_COOKIE && value === SESSION_COOKIE_VALUE;
  });
}
