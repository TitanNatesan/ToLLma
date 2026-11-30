"use client";

import type { ReactNode } from "react";
import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { cn } from "@/lib/utils";
import { fmtPct } from "@/lib/format";

export interface KpiCardProps {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  changePct?: number | null;
  changeLabel?: string;
  /** Which direction is healthy (admin error-rate tiles invert: down is good). */
  goodDirection?: "up" | "down";
  icon?: ReactNode;
  /** Optional trailing sparkline (analytics tiles). */
  spark?: ReactNode;
  testId?: string;
  className?: string;
  /** Percent-change formatter: admin fmtPct vs analytics abs-toFixed. */
  valueFormat?: (pct: number) => string;
}

/** Shared KPI tile: label, prominent value, optional period-over-period change.
 *  Converges admin `KpiCard` (fmtPct, goodDirection, "vs prev") and analytics
 *  `KpiCard` (abs-toFixed, spark slot, "vs previous period") — the thin
 *  wrappers in `admin/components/KpiCard` and `analytics/components/KpiCard`
 *  supply each site's defaults so rendered output is unchanged. Base classes
 *  are the union of both (analytics `transition-all` + `hover:shadow-sm`
 *  win; the only visual delta, on hover). */
export function KpiCard({
  label,
  value,
  sub,
  changePct,
  changeLabel = "vs prev",
  goodDirection = "up",
  icon,
  spark,
  testId,
  className,
  valueFormat = fmtPct,
}: KpiCardProps) {
  const direction =
    changePct === null || changePct === undefined || changePct === 0
      ? "flat"
      : changePct > 0
        ? "up"
        : "down";
  const good =
    direction === "flat" ? "flat" : direction === "up" === (goodDirection === "up") ? "good" : "bad";
  const TrendIcon = direction === "up" ? ArrowUpRight : direction === "down" ? ArrowDownRight : Minus;

  return (
    <div
      className={cn(
        "group flex flex-col justify-between rounded-xl border border-zinc-200 bg-white p-4 transition-all",
        "hover:border-zinc-300 hover:shadow-sm dark:border-zinc-800 dark:bg-zinc-950 dark:hover:border-zinc-700",
        className,
      )}
      data-testid={testId}
    >
      <div className="flex items-start justify-between gap-2">
        <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">{label}</span>
        {icon && (
          <span className="text-zinc-300 transition-colors group-hover:text-tollma-500 dark:text-zinc-600">
            {icon}
          </span>
        )}
      </div>
      {spark ? (
        <div className="mt-2 flex items-end justify-between gap-3">
          <div className="min-w-0">
            <p className="truncate text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
              {value}
            </p>
            {sub && <p className="mt-0.5 truncate text-[11px] text-zinc-400">{sub}</p>}
          </div>
          <div className="shrink-0 opacity-80">{spark}</div>
        </div>
      ) : (
        <>
          <p className="mt-2 truncate text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
            {value}
          </p>
          {sub && <p className="mt-0.5 truncate text-[11px] text-zinc-400">{sub}</p>}
        </>
      )}
      {changePct !== undefined && (
        <p
          className={cn(
            "mt-2 flex items-center gap-1 text-[11px] font-medium",
            good === "good" && "text-emerald-600 dark:text-emerald-400",
            good === "bad" && "text-red-600 dark:text-red-400",
            good === "flat" && "text-zinc-400",
          )}
          data-testid={testId ? `${testId}-change` : undefined}
        >
          <TrendIcon className="size-3" />
          {changePct === null ? "No prior data" : valueFormat(changePct)}
          <span className="font-normal text-zinc-400">{changeLabel}</span>
        </p>
      )}
    </div>
  );
}
