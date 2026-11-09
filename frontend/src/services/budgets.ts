/**
 * Budget pool API client (`/api/v1/budgets/pools/*`).
 *
 * Session-authenticated and owner-scoped: the backend resolves visibility
 * from the session (own user/key scopes + ACTIVE-member orgs), so no owner
 * id is ever sent beyond the pool's own `scope_id`.
 *
 * Follows the `@/services/apiKeys` pattern: resolved API base, bearer +
 * httpOnly cookie credentials, one silent refresh-and-retry on 401, and
 * `ApiError` wrapping.
 */

import { ApiError } from "@/services/api";
import { getAccessToken, setStoredAccessToken, useAuthStore } from "@/store/auth";
import type {
  BudgetPool,
  BudgetPoolCreateInput,
  BudgetPoolEvent,
  BudgetPoolPatchInput,
} from "@/types/budgets";

const BASE = "/api/v1/budgets/pools";

// Server components resolve BACKEND_URL (service name); client components
// fall back to NEXT_PUBLIC_API_URL (host-mapped port for the browser).
function apiBase(): string {
  if (typeof window !== "undefined") {
    if (window.location.hostname && window.location.hostname !== "localhost" && window.location.hostname !== "127.0.0.1") {
      return `${window.location.protocol}//${window.location.hostname}:8000`;
    }
  }
  return process.env.BACKEND_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
}

async function request<T>(path: string, init?: RequestInit, retry = true): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(`${apiBase()}${path}`, {
    cache: "no-store",
    credentials: "include", // httpOnly session cookies
    ...init,
    headers,
  });

  if (res.status === 401 && retry) {
    // Access token may have expired mid-session: one silent refresh, then retry.
    const refreshed = await fetch(`${apiBase()}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
      credentials: "include",
    }).catch(() => null);
    if (refreshed?.ok) {
      const data = (await refreshed.json().catch(() => null)) as { access_token?: string } | null;
      if (data?.access_token) {
        setStoredAccessToken(data.access_token);
        useAuthStore.getState().setAccessToken(data.access_token);
      }
      return request<T>(path, init, false);
    }
    useAuthStore.getState().reset();
  }

  if (res.status === 204) return undefined as T;

  if (!res.ok) {
    const body = await res.text().catch(() => "");
    let data: unknown = body;
    try {
      data = JSON.parse(body);
    } catch {
      // not JSON
    }
    const method = init?.method ?? "GET";
    throw new ApiError(
      res.status,
      res.statusText,
      data,
      `${method} ${path} -> ${res.status} ${body.slice(0, 200)}`,
    );
  }
  return res.json() as Promise<T>;
}

const get = <T,>(path: string) => request<T>(path);
const post = <T,>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const patch = <T,>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });
const del = <T,>(path: string) => request<T>(path, { method: "DELETE" });

const poolPath = (id: string) => `${BASE}/${encodeURIComponent(id)}`;

/** Human-readable message from an ApiError (FastAPI `detail` when present). */
export function budgetErrorMessage(error: unknown, fallback = "Something went wrong"): string {
  if (error instanceof ApiError) {
    const data = error.data;
    if (data && typeof data === "object" && "detail" in data) {
      const detail = (data as { detail: unknown }).detail;
      if (typeof detail === "string" && detail.trim()) return detail;
      if (Array.isArray(detail) && detail.length > 0) {
        const first = detail[0] as { msg?: unknown };
        if (typeof first?.msg === "string") return first.msg;
      }
    }
    if (error.status === 404) return "This budget pool no longer exists.";
    if (error.status === 422) return "The pool was rejected — check the scope, limit and threshold.";
    if (error.status >= 500) return "The server could not complete the request.";
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

export function isBudgetStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** Pools visible to the caller, newest first (backend ordering). */
export function listBudgetPools(): Promise<BudgetPool[]> {
  return get<BudgetPool[]>(BASE);
}

export function getBudgetPool(id: string): Promise<BudgetPool> {
  return get<BudgetPool>(poolPath(id));
}

export function createBudgetPool(body: BudgetPoolCreateInput): Promise<BudgetPool> {
  return post<BudgetPool>(BASE, body);
}

export function patchBudgetPool(id: string, body: BudgetPoolPatchInput): Promise<BudgetPool> {
  return patch<BudgetPool>(poolPath(id), body);
}

export function deleteBudgetPool(id: string): Promise<void> {
  return del<void>(poolPath(id));
}

/** Append-only threshold/reset ledger for one pool (newest first). */
export function listBudgetPoolEvents(id: string, limit = 100): Promise<BudgetPoolEvent[]> {
  // Mirror the backend clamp (1..500) so callers cannot build a rejected URL.
  const clamped = Math.max(1, Math.min(Math.floor(limit), 500));
  return get<BudgetPoolEvent[]>(`${poolPath(id)}/events?limit=${clamped}`);
}
