/**
 * Budget pool types (`/api/v1/budgets/pools/*`).
 *
 * Mirrors `backend/src/tollms/api/budgets/schemas.py`. Money arrives as
 * Pydantic `Decimal` (number | string); spend math stays in micro-USD
 * integers on the wire (`spent_micros` / `balance_micros`). Secrets never
 * appear here — pools carry caps only.
 */

import type { Numeric } from "./apiKeys";

/** Pool owner dimension. `agent` arrives with agents (P4) — the backend 422s it today. */
export type BudgetScopeType = "user" | "org" | "key" | "agent";

/** Spend window the cap applies to. */
export type BudgetWindow = "rolling" | "calendar_month";

export interface BudgetPool {
  id: string;
  scope_type: string;
  scope_id: string;
  window: string;
  limit_usd: Numeric;
  notify_at_pct: number;
  spent_micros: number;
  balance_micros: number;
  created_at: string;
  updated_at: string;
}

export interface BudgetPoolCreateInput {
  scope_type: BudgetScopeType;
  scope_id: string;
  window: BudgetWindow;
  limit_usd: number;
  notify_at_pct?: number;
}

export interface BudgetPoolPatchInput {
  limit_usd?: number | null;
  notify_at_pct?: number | null;
}

/** Append-only threshold/reset ledger row. `kind` is `threshold_exceeded` | `reset`. */
export interface BudgetPoolEvent {
  id: string;
  pool_id: string;
  kind: string;
  created_at: string;
}
