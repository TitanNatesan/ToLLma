/**
 * Platform admin API client (`/api/admin/*`).
 *
 * Every response is pre-aggregated server-side: counts, tokens, costs,
 * latencies, names and statuses only — never message content.
 *
 * Delegates transport to `withRefresh` in `@/services/api` (store-only token
 * persistence, admin error shape, no 204 handling — same contract as the
 * previous local helper): resolved API base, bearer + httpOnly cookie auth,
 * one silent refresh-and-retry on 401, and `ApiError` wrapping.
 */

import { ApiError, withRefresh } from "@/services/api";
import type {
  AdminApiKeys,
  AdminCache,
  AdminCosts,
  AdminDashboard,
  AdminErrors,
  AdminHealth,
  AdminMedia,
  AdminModels,
  AdminProviders,
  AdminQueryParams,
  AdminTokens,
  AdminUsage,
  AdminUsers,
} from "@/types/admin";

async function adminGet<T>(path: string, retry = true): Promise<T> {
  return withRefresh<T>(path, undefined, retry, {
    persist: "store",
    handle204: false,
    formatError: (_method, p, status, body) => `GET ${p} -> ${status} ${body.slice(0, 200)}`,
  });
}

function query(params: AdminQueryParams): string {
  const q = new URLSearchParams({ preset: params.preset, timezone: params.timezone });
  if (params.granularity) q.set("granularity", params.granularity);
  if (params.limit !== undefined) q.set("limit", String(params.limit));
  if (params.search) q.set("search", params.search);
  return q.toString();
}

/** 403 means the account is not a platform administrator. */
export function isForbiddenError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

export function getAdminDashboard(params: AdminQueryParams): Promise<AdminDashboard> {
  return adminGet<AdminDashboard>(`/api/admin/dashboard?${query(params)}`);
}

export function getAdminUsage(params: AdminQueryParams): Promise<AdminUsage> {
  return adminGet<AdminUsage>(`/api/admin/usage?${query(params)}`);
}

export function getAdminCosts(params: AdminQueryParams): Promise<AdminCosts> {
  return adminGet<AdminCosts>(`/api/admin/costs?${query(params)}`);
}

export function getAdminTokens(params: AdminQueryParams): Promise<AdminTokens> {
  return adminGet<AdminTokens>(`/api/admin/tokens?${query(params)}`);
}

export function getAdminCache(params: AdminQueryParams): Promise<AdminCache> {
  return adminGet<AdminCache>(`/api/admin/cache?${query(params)}`);
}

export function getAdminMedia(params: AdminQueryParams): Promise<AdminMedia> {
  return adminGet<AdminMedia>(`/api/admin/media?${query(params)}`);
}

export function getAdminErrors(params: AdminQueryParams): Promise<AdminErrors> {
  return adminGet<AdminErrors>(`/api/admin/errors?${query(params)}`);
}

export function getAdminModels(params: AdminQueryParams): Promise<AdminModels> {
  return adminGet<AdminModels>(`/api/admin/models?${query(params)}`);
}

export function getAdminProviders(params: AdminQueryParams): Promise<AdminProviders> {
  return adminGet<AdminProviders>(`/api/admin/providers?${query(params)}`);
}

export function getAdminUsers(params: AdminQueryParams): Promise<AdminUsers> {
  return adminGet<AdminUsers>(`/api/admin/users?${query(params)}`);
}

/** Health is platform-wide (not range-scoped); extra query params are ignored. */
export function getAdminHealth(): Promise<AdminHealth> {
  return adminGet<AdminHealth>("/api/admin/health");
}

/** Platform-wide API-key inventory and usage analytics. */
export function getAdminApiKeys(params: AdminQueryParams): Promise<AdminApiKeys> {
  return adminGet<AdminApiKeys>(`/api/admin/api-keys?${query(params)}`);
}
