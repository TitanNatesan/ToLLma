import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { SESSION_COOKIE, SESSION_COOKIE_VALUE, isPublicPath } from "@/lib/public-paths";

// Presence-cookie gate (Next 16 proxy convention). The session itself lives
// in httpOnly cookies verified by the backend; this only routes navigation.
export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (isPublicPath(pathname)) {
    return NextResponse.next();
  }
  if (pathname.startsWith("/_next") || pathname.startsWith("/api/") || pathname.includes(".")) {
    return NextResponse.next();
  }
  const hasSession = request.cookies.get(SESSION_COOKIE)?.value === SESSION_COOKIE_VALUE;
  if (!hasSession) {
    return NextResponse.redirect(new URL("/login", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
