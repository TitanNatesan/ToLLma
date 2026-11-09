"use client";

import { useQuery } from "@tanstack/react-query";
import {
  getTrace,
  isTraceStatus,
  listTraces,
  type TraceListParams,
  type TraceScope,
} from "@/services/traces";

export const TRACE_KEYS = {
  all: ["traces"] as const,
  list: (params: TraceListParams) => ["traces", "list", params] as const,
  detail: (traceId: string) => ["traces", "detail", traceId] as const,
};

function noRetry404(count: number, e: Error) {
  return isTraceStatus(e, 404) ? false : count < 1;
}

export function useTraces(params: TraceListParams, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: TRACE_KEYS.list(params),
    queryFn: () => listTraces(params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
    enabled: options?.enabled ?? true,
  });
}

export function useTrace(traceId: string | null, scope: TraceScope | null) {
  return useQuery({
    queryKey: TRACE_KEYS.detail(traceId ?? ""),
    queryFn: () => getTrace(traceId!, scope!),
    enabled: !!traceId && !!scope,
    retry: noRetry404,
  });
}
