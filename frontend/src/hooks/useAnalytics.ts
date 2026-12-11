"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getAnalyticsBreakdown,
  getAnalyticsConversations,
  getAnalyticsHeatmap,
  getAnalyticsModels,
  getAnalyticsPerformance,
  getAnalyticsSummary,
  getAnalyticsTimeseries,
} from "@/services/api";
import type { AnalyticsGranularity, AnalyticsRangeParams, ModelSort } from "@/types";

/** The user's browser timezone drives every backend range/bucket calculation. */
export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function analyticsKey(kind: string, params: AnalyticsRangeParams, extra?: string) {
  return [
    "analytics",
    kind,
    params.preset,
    params.tz,
    params.start ?? "",
    params.end ?? "",
    extra ?? "",
  ] as const;
}

/** Gate for deferred below-fold queries; range data is slow-moving (60s stale). */
export interface AnalyticsQueryOpts {
  enabled?: boolean;
}

export function useAnalyticsSummary(params: AnalyticsRangeParams, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("summary", params),
    queryFn: () => getAnalyticsSummary(params),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsTimeseries(
  params: AnalyticsRangeParams,
  granularity?: AnalyticsGranularity,
  opts?: AnalyticsQueryOpts,
) {
  return useQuery({
    queryKey: analyticsKey("timeseries", params, granularity ?? "auto"),
    queryFn: () => getAnalyticsTimeseries(params, granularity),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsBreakdown(params: AnalyticsRangeParams, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("breakdown", params),
    queryFn: () => getAnalyticsBreakdown(params),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsModels(params: AnalyticsRangeParams, sort: ModelSort, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("models", params, sort),
    queryFn: () => getAnalyticsModels(params, sort),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsHeatmap(params: AnalyticsRangeParams, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("heatmap", params),
    queryFn: () => getAnalyticsHeatmap(params),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsPerformance(params: AnalyticsRangeParams, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("performance", params),
    queryFn: () => getAnalyticsPerformance(params),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsConversations(params: AnalyticsRangeParams, opts?: AnalyticsQueryOpts) {
  return useQuery({
    queryKey: analyticsKey("conversations", params),
    queryFn: () => getAnalyticsConversations(params),
    enabled: opts?.enabled ?? true,
    staleTime: 60_000,
  });
}

export function useAnalyticsRefresh() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: ["analytics"] });
}
