/** Admin dashboard display formatting. Presentation only — every number
 *  arrives pre-aggregated from the backend.
 *
 *  Canonical implementations live in `@/lib/format` (N2 consolidation);
 *  this module re-exports them so existing `./format` importers keep
 *  working. Admin-only helpers stay defined here.
 */

export {
  fmtBucket,
  fmtBucketFull,
  fmtDate,
  fmtDateTime,
  fmtMoney,
  fmtMs,
  fmtNumber,
  fmtPct,
  fmtRelative,
  toNumber,
} from "@/lib/format";

import { toNumber } from "@/lib/format";

/** 1234 -> "1.2k", 2_500_000 -> "2.5M" — compact axis/KPI values. */
export function fmtCompact(value: unknown): string {
  const n = toNumber(value);
  const abs = Math.abs(n);
  if (abs >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`;
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return Math.round(n).toLocaleString("en-US");
}

/** Fraction rates (0..1) — hit rate, cached share, estimated share. */
export function fmtRate(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

/** Error rates arrive already in percent (0..100) from the admin API. */
export function fmtPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !isFinite(value)) return "—";
  return `${value.toFixed(digits)}%`;
}

export function fmtBytes(value: unknown): string {
  const n = toNumber(value);
  if (n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  const scaled = n / Math.pow(1024, index);
  return `${scaled.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

export function fmtUptime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !isFinite(seconds)) return "—";
  if (seconds >= 86_400) return `${(seconds / 86_400).toFixed(1)}d`;
  if (seconds >= 3_600) return `${(seconds / 3_600).toFixed(1)}h`;
  if (seconds >= 60) return `${Math.floor(seconds / 60)}m`;
  return `${Math.floor(seconds)}s`;
}

/** Truncate long model/provider identifiers in chart axes. */
export function truncateLabel(value: string, max = 26): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}
