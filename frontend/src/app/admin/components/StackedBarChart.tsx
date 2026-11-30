"use client";

import { Bar, BarChart } from "recharts";
import { chartColor } from "@/components/charts/palette";
import { useChartHeight } from "@/components/charts/useChartHeight";
import {
  AdminCategoryAxis,
  AdminChartGrid,
  AdminChartShell,
  AdminChartTooltip,
  AdminLegend,
  AdminValueAxis,
} from "./AdminChartShell";
import type { TrendSeries } from "./TrendChart";

interface StackedBarChartProps {
  data: Array<Record<string, number | string>>;
  series: TrendSeries[];
  xKey?: string;
  height?: number;
  valueFormat?: (value: number) => string;
  labelFormat?: (label: string) => string;
  /** Tooltip title format (defaults to `labelFormat`). */
  tooltipLabelFormat?: (label: string) => string;
  axisFormat?: (value: number) => string;
  testId?: string;
  ariaLabel: string;
}

/** Recharts stacked bar for token/cost composition over time. */
export function StackedBarChart({
  data,
  series,
  xKey = "bucket",
  height: heightProp,
  valueFormat,
  labelFormat,
  tooltipLabelFormat,
  axisFormat,
  testId,
  ariaLabel,
}: StackedBarChartProps) {
  const fallbackHeight = useChartHeight(260);
  const height = heightProp ?? fallbackHeight;
  const tooltipFormat = tooltipLabelFormat ?? labelFormat;
  return (
    <AdminChartShell ariaLabel={ariaLabel} testId={testId} height={height}>
      <BarChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <AdminChartGrid />
        <AdminCategoryAxis dataKey={xKey} labelFormat={labelFormat} />
        <AdminValueAxis axisFormat={axisFormat} />
        <AdminChartTooltip
          valueFormat={valueFormat}
          labelFormat={tooltipFormat ? (value) => tooltipFormat(String(value)) : undefined}
          cursor={{ fill: "rgba(113,113,122,0.08)" }}
        />
        {series.length > 0 && <AdminLegend />}
        {series.map((s, index) => (
          <Bar
            key={s.key}
            dataKey={s.key}
            name={s.name}
            stackId="stack"
            fill={s.color ?? chartColor(index)}
            stroke="none"
            isAnimationActive={false}
          />
        ))}
      </BarChart>
    </AdminChartShell>
  );
}
