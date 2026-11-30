"use client";

import type { ReactNode } from "react";
import { KpiCard as SharedKpiCard } from "@/components/ui/KpiCard";
import { SectionCard as SharedSectionCard } from "@/components/ui/SectionCard";

interface KpiCardProps {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  changePct?: number | null;
  changeLabel?: string;
  icon?: ReactNode;
  spark?: ReactNode;
  testId?: string;
  className?: string;
  valueFormat?: (pct: number) => string;
}

/** Analytics KPI tile: shared card with the analytics change-label default
 *  and absolute-percent formatting. */
export function KpiCard({
  changeLabel = "vs previous period",
  valueFormat = (pct: number) => `${Math.abs(pct).toFixed(1)}%`,
  ...rest
}: KpiCardProps) {
  return <SharedKpiCard changeLabel={changeLabel} valueFormat={valueFormat} {...rest} />;
}

interface SectionCardProps {
  id?: string;
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  testId?: string;
}

/** Consistent analytics section shell (anchor target + header + body). */
export function SectionCard({ id, title, description, action, children, className, testId }: SectionCardProps) {
  return (
    <SharedSectionCard
      id={id}
      title={title}
      description={description}
      action={action}
      className={className}
      testId={testId}
    >
      {children}
    </SharedSectionCard>
  );
}
