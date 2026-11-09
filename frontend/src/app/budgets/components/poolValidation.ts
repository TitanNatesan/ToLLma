/** Client-side validation for the pool create/edit form (backend remains the source of truth). */

import type { BudgetScopeType, BudgetWindow } from "@/types/budgets";

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const POOL_SCOPES: ReadonlyArray<{ value: BudgetScopeType; label: string }> = [
  { value: "user", label: "User" },
  { value: "org", label: "Organization" },
  { value: "key", label: "API key" },
];

export const POOL_WINDOWS: ReadonlyArray<{ value: BudgetWindow; label: string }> = [
  { value: "rolling", label: "Rolling" },
  { value: "calendar_month", label: "Calendar month" },
];

export interface PoolFormValues {
  scopeType: BudgetScopeType;
  scopeId: string;
  window: BudgetWindow;
  limitUsd: string;
  notifyAtPct: string;
}

/** Returns the first blocking error, or null when the form may submit. */
export function validatePoolForm(values: PoolFormValues): string | null {
  if (!values.scopeId.trim()) return "Scope ID is required.";
  if (!UUID_RE.test(values.scopeId.trim())) {
    return "Scope ID must be a UUID (user, organization or key id).";
  }
  const limit = Number(values.limitUsd);
  if (values.limitUsd.trim() === "" || !Number.isFinite(limit)) {
    return "Limit is required.";
  }
  if (limit <= 0) return "Limit must be greater than $0.";
  if (limit > 1_000_000_000) return "Limit must be at most $1,000,000,000.";
  const notify = Number(values.notifyAtPct);
  if (values.notifyAtPct.trim() === "" || !Number.isFinite(notify)) {
    return "Notify threshold is required.";
  }
  if (!Number.isInteger(notify) || notify < 1 || notify > 100) {
    return "Notify threshold must be a whole number from 1 to 100.";
  }
  return null;
}

/** Wire payload for POST /pools (validated strings parsed to numbers). */
export interface PoolCreatePayload {
  scope_type: BudgetScopeType;
  scope_id: string;
  window: BudgetWindow;
  limit_usd: number;
  notify_at_pct: number;
}

/** Parse validated strings into the wire payload (call only after validatePoolForm passes). */
export function poolFormToCreate(values: PoolFormValues): PoolCreatePayload {
  return {
    scope_type: values.scopeType,
    scope_id: values.scopeId.trim(),
    window: values.window,
    limit_usd: Number(values.limitUsd),
    notify_at_pct: Number(values.notifyAtPct),
  };
}
