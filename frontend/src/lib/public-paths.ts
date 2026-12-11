/**
 * Public routes + the session-presence cookie, shared by the edge proxy
 * (`proxy.ts`) and the client shell (`components/Shell.tsx`) so the two
 * gates can never drift.
 *
 * Public routes are reachable without a session and render standalone (no
 * sidebar / login form): auth pages, share links, and the trust/legal pages.
 *
 * Cookie rule: the backend sets `tollma_session=1` (readable, path=/,
 * SameSite=Lax, refresh-token lifetime) on login/refresh and deletes it on
 * logout. It is a non-sensitive presence marker only - the real session
 * lives in the httpOnly access/refresh cookies. Every gate MUST check the
 * value `=== "1"`, never mere presence: deleting a cookie writes an empty
 * value, so a leftover `tollma_session=` would otherwise read as a session.
 *
 * Deliberately NOT public: `/docs`. Its section nav is portaled into the
 * AppShell sidebar (`docs/components/DocBlock.tsx`), so anonymous access
 * would strip the navigation, and the navigation e2e specs assert the shell
 * on `/docs` for signed-in users. Revisit together with a docs-owned layout
 * before listing it here.
 */
export const PUBLIC_PATHS = [
  "/login",
  "/signup",
  "/verify",
  "/invite",
  "/auth/callback",
  "/auth/forgot-password",
  "/auth/reset-password",
  "/share",
  "/health",
  "/legal",
  "/trust/disclosure",
  "/trust/subprocessors",
  "/trust/security",
] as const;

export const SESSION_COOKIE = "tollma_session";
export const SESSION_COOKIE_VALUE = "1";

/** True for an exact public path or any nested route under it. */
export function isPublicPath(pathname: string): boolean {
  return PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}
