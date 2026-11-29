/**
 * Shared display formatting — single source of truth (N2 consolidation).
 * Presentation only: every number arrives pre-aggregated from the backend.
 *
 * Canonical behavior follows the former admin implementation (UTC,
 * deterministic) except where noted:
 * - `fmtNumber(null)` returns "—" (analytics) instead of "0" (old admin).
 * - `fmtPct` keeps the `digits` parameter (old admin); the analytics
 *   `withSign` flag is dropped — no caller used it.
 * - `fmtBucket`/`fmtBucketFull` render in UTC (old admin); the analytics
 *   copy rendered in local time.
 */

export type BucketGranularity = "hour" | "day" | "week" | "month";

/** Decimal-as-string (or number) to a finite number for charts. */
export function toNumber(value: unknown): number {
  const n = typeof value === "number" ? value : parseFloat(String(value ?? ""));
  return isFinite(n) ? n : 0;
}

export function fmtMoney(value: unknown): string {
  const n = toNumber(value);
  if (n === 0) return "$0";
  if (Math.abs(n) < 0.01) return `$${n.toFixed(4)}`;
  if (Math.abs(n) < 1) return `$${n.toFixed(3)}`;
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function fmtNumber(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : parseFloat(String(value));
  if (!isFinite(n)) return "—";
  return Math.round(n).toLocaleString("en-US");
}

export function fmtMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !isFinite(value)) return "—";
  if (value >= 60_000) return `${(value / 60_000).toFixed(1)}m`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(2)}s`;
  return `${Math.round(value)}ms`;
}

/** Percent change (values arrive already in percent). */
export function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

export function fmtFloat(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !isFinite(value)) return "—";
  return value.toFixed(digits);
}

/** Bucket labels arrive as UTC instants; display in UTC for deterministic reads. */
export function fmtBucket(bucket: string, granularity: BucketGranularity = "day"): string {
  const date = new Date(bucket);
  if (isNaN(date.getTime())) return bucket;
  if (granularity === "hour") {
    return date.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" });
  }
  if (granularity === "month") {
    return date.toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
  }
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

export function fmtBucketFull(bucket: string, granularity: BucketGranularity = "day"): string {
  const date = new Date(bucket);
  if (isNaN(date.getTime())) return bucket;
  if (granularity === "hour") {
    return date.toLocaleString("en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZone: "UTC",
    });
  }
  return date.toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date.getTime())) return "—";
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date.getTime())) return "—";
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  });
}

export function fmtRelative(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date.getTime())) return "—";
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3_600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3_600)}h ago`;
  if (seconds < 7 * 86_400) return `${Math.floor(seconds / 86_400)}d ago`;
  return fmtDate(iso);
}
