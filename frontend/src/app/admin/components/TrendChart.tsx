"use client";

import { Area, AreaChart } from "recharts";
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

export interface TrendSeries {
  key: string;
  name: string;
  color?: string;
}

interface TrendChartProps {
  data: Array<Record<string, number | string>>;
  series: TrendSeries[];
  xKey?: string;
  height?: number;
  /** Stack series into a composition (e.g. token kinds). */
  stacked?: boolean;
  valueFormat?: (value: number) => string;
  /** Axis tick label format. */
  labelFormat?: (label: string) => string;
  /** Tooltip title format (defaults to `labelFormat`). */
  tooltipLabelFormat?: (label: string) => string;
  axisFormat?: (value: number) => string;
  testId?: string;
  ariaLabel: string;
}

/** Recharts area/stacked-area trend with shared tooltip and accessible label. */
export function TrendChart({
  data,
  series,
  xKey = "bucket",
  height: heightProp,
  stacked = false,
  valueFormat,
  labelFormat,
  tooltipLabelFormat,
  axisFormat,
  testId,
  ariaLabel,
}: TrendChartProps) {
  const fallbackHeight = useChartHeight(260);
  const height = heightProp ?? fallbackHeight;
  const tooltipFormat = tooltipLabelFormat ?? labelFormat;
  return (
    <AdminChartShell ariaLabel={ariaLabel} testId={testId} height={height}>
      <AreaChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <AdminChartGrid />
        <AdminCategoryAxis dataKey={xKey} labelFormat={labelFormat} />
        <AdminValueAxis axisFormat={axisFormat} />
        <AdminChartTooltip
          valueFormat={valueFormat}
          labelFormat={tooltipFormat ? (value) => tooltipFormat(String(value)) : undefined}
          cursor={{ stroke: "#a1a1aa", strokeDasharray: "3 3" }}
        />
        {series.length > 0 && <AdminLegend />}
        {series.map((s, index) => (
          <Area
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.name}
            stackId={stacked ? "stack" : undefined}
            stroke={s.color ?? chartColor(index)}
            fill={s.color ?? chartColor(index)}
            fillOpacity={stacked ? 0.35 : 0.16}
            strokeWidth={2}
            dot={false}
            activeDot={{ r: 3 }}
            isAnimationActive={false}
          />
        ))}
      </AreaChart>
    </AdminChartShell>
  );
}
