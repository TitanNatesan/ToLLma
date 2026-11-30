"use client";

import type { ComponentProps, ReactNode } from "react";
import { CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartTooltip } from "./ChartTooltip";
import type { ChartTooltipProps } from "./ChartTooltip";

type TooltipCursor = ComponentProps<typeof Tooltip>["cursor"];

/** Accessible admin chart frame: role=img + aria-label + ResponsiveContainer.
 *  All five admin recharts wrappers (Trend, StackedBar, Donut, HBar, live
 *  metrics) render through this so a11y, container sizing and text tones
 *  stay identical. Chart-type specifics (Area/Bar/Pie + custom axes) stay
 *  in the wrappers. Hand-rolled charts (zoom/ranking) and the api-keys
 *  analytics stack are untouched. */
export function AdminChartShell({
  ariaLabel,
  testId,
  height,
  header,
  children,
}: {
  ariaLabel: string;
  testId?: string;
  height: number;
  /** Optional heading rendered inside the frame above the chart (live metrics). */
  header?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div
      role="img"
      aria-label={ariaLabel}
      data-testid={testId}
      className="w-full text-zinc-400 dark:text-zinc-500"
    >
      {header}
      <ResponsiveContainer width="100%" height={height}>
        {children as React.ReactElement}
      </ResponsiveContainer>
    </div>
  );
}

/** Shared grid: dashed horizontal lines, theme-aware stroke. */
export function AdminChartGrid() {
  return (
    <CartesianGrid strokeDasharray="3 3" vertical={false} className="stroke-zinc-200 dark:stroke-zinc-800" />
  );
}

const axisTick = { fill: "currentColor", fontSize: 10 } as const;

/** Shared categorical x-axis (time buckets / UTC clock labels). */
export function AdminCategoryAxis({
  dataKey = "bucket",
  labelFormat,
  minTickGap = 28,
}: {
  dataKey?: string;
  labelFormat?: (label: string) => string;
  minTickGap?: number;
}) {
  return (
    <XAxis
      dataKey={dataKey}
      tick={axisTick}
      tickLine={false}
      axisLine={false}
      minTickGap={minTickGap}
      tickFormatter={labelFormat}
    />
  );
}

/** Shared numeric y-axis. */
export function AdminValueAxis({
  width = 52,
  axisFormat,
  domain,
}: {
  width?: number;
  axisFormat?: (value: number) => string;
  domain?: [number | "auto", number | "auto"];
}) {
  return (
    <YAxis
      tick={axisTick}
      tickLine={false}
      axisLine={false}
      width={width}
      domain={domain}
      tickFormatter={axisFormat}
    />
  );
}

type TooltipLabelFormat = ChartTooltipProps["labelFormat"];

/** Shared tooltip: ChartTooltip (value format + optional per-point hint)
 *  with a per-chart cursor. Each wrapper keeps its own cursor + value
 *  format so hover output is unchanged. */
export function AdminChartTooltip({
  valueFormat,
  labelFormat,
  cursor,
}: {
  valueFormat?: (value: number) => string;
  labelFormat?: TooltipLabelFormat;
  cursor?: TooltipCursor;
}) {
  return <Tooltip content={<ChartTooltip valueFormat={valueFormat} labelFormat={labelFormat} />} cursor={cursor} />;
}

/** Shared legend: circle-8 swatches, 11px zinc labels. */
export function AdminLegend() {
  return (
    <Legend
      iconType="circle"
      iconSize={8}
      wrapperStyle={{ fontSize: 11 }}
      formatter={(value) => <span className="text-[11px] text-zinc-500 dark:text-zinc-400">{value}</span>}
    />
  );
}
