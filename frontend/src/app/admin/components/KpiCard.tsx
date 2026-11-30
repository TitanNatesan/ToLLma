"use client";

import type { ReactNode } from "react";
import { KpiCard as SharedKpiCard } from "@/components/ui/KpiCard";

export interface KpiCardProps {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  changePct?: number | null;
  changeLabel?: string;
  /** Which direction is healthy (error rate inverts: down is good). */
  goodDirection?: "up" | "down";
  icon?: ReactNode;
  testId?: string;
  className?: string;
}

/** Admin KPI tile: shared card with the admin change-label default. */
export function KpiCard({ changeLabel = "vs prev", ...rest }: KpiCardProps) {
  return <SharedKpiCard changeLabel={changeLabel} {...rest} />;
}
