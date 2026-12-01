"use client";

// Shell = auth gate + providers: session check, QueryProvider, and top-level
// overlays. Sidebar layout + palettes live in ui/AppShell (rendered by Shell).

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";
import { QueryProvider } from "@/lib/query";
import { AppShell, DeletionWarningScreen, Toaster, TooltipProvider } from "@/components/ui";
import { AuthCard } from "@/components/auth/AuthCard";
import { getCurrentUser } from "@/services/api";
import { usePreferencesSync } from "@/hooks/useSettings";
import { clearAuthAndCredentialCache, hasSessionCookie, useAuthStore } from "@/store/auth";
import { Loader2 } from "lucide-react";

const BARE_PATHS = ["/login", "/signup", "/verify", "/invite", "/auth/callback", "/auth/forgot-password", "/auth/reset-password", "/share", "/health", "/legal", "/trust/disclosure", "/trust/subprocessors"];

/** Loads server preferences into the settings store once a session exists.
 *  Lives inside QueryProvider (Shell itself renders outside it). */
function PreferencesSync({ enabled }: { enabled: boolean }) {
  usePreferencesSync(enabled);
  return null;
}

export function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const user = useAuthStore((s) => s.user);
  const checked = useAuthStore((s) => s.checked);
  const setUser = useAuthStore((s) => s.setUser);
  const setChecked = useAuthStore((s) => s.setChecked);
  const reset = useAuthStore((s) => s.reset);

  // Session bootstrap: presence cookie -> load user -> store.
  useEffect(() => {
    if (!hasSessionCookie()) {
      clearAuthAndCredentialCache();
      setChecked();
      return;
    }
    getCurrentUser()
      .then((u) => {
        setUser(u);
        setChecked();
      })
      .catch(() => {
        reset();
        setChecked();
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const bare = BARE_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));

  useEffect(() => {
    if (checked && !user && !bare) {
      clearAuthAndCredentialCache();
      router.replace("/login");
    }
  }, [checked, user, bare, router]);

  // Rescue: an authenticated, verified user has no business on the
  // login/signup forms. The form-level router.push after a 200 login can be
  // swallowed by stale router state on the logout -> login re-entry path,
  // stranding a valid session on /login with no banner. Bounce to "/" (or
  // the pending invite target, mirroring AuthCard.afterAuth) so a 200 login
  // ALWAYS lands inside the app. Unverified users are mid-verification
  // (signup parks them on /login deliberately) and are left alone.
  // Primitive deps (rerender-dependencies): re-run only when the gate
  // inputs change, not on unrelated user object updates.
  const verifiedUser = user?.email_verified === true;
  useEffect(() => {
    if (!checked || !user || !verifiedUser) return;
    if (pathname !== "/login" && pathname !== "/signup") return;
    let invite: string | null = null;
    try {
      invite =
        new URLSearchParams(window.location.search).get("invite") ??
        window.sessionStorage.getItem("tollma_invite_token");
    } catch {
      invite = null;
    }
    router.replace(
      invite ? `/organizations/invites?token=${encodeURIComponent(invite)}` : "/",
    );
  }, [checked, user, verifiedUser, pathname, router]);

  let content: React.ReactNode;
  if (bare) {
    content = children;
  } else if (!checked) {
    content = (
      <div role="status" className="flex h-dvh w-screen items-center justify-center gap-2 bg-zinc-50 dark:bg-zinc-950">
        <Loader2 className="size-6 animate-spin text-zinc-400" aria-hidden="true" />
        <span className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</span>
      </div>
    );
  } else if (!user) {
    content = <AuthCard initialMode="login" />;
  } else if (user.deletion_scheduled_for) {
    // Phase 7 hard gate: pending-deletion accounts never see the AppShell.
    content = <DeletionWarningScreen />;
  } else {
    content = <AppShell>{children}</AppShell>;
  }

  return (
    <QueryProvider>
      <TooltipProvider>
        {content}
        <PreferencesSync enabled={!!user && !user.deletion_scheduled_for} />
        <Toaster />
      </TooltipProvider>
    </QueryProvider>
  );
}
