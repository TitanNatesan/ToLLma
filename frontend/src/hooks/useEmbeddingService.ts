"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "@/services/api";
import {
  benchmarkEmbedding,
  downloadEmbeddingModel,
  getEmbeddingStatus,
  listEmbeddingCatalog,
  listEmbeddingDownloads,
  planEmbeddingConfig,
  switchEmbeddingModel,
  type BenchmarkRead,
  type BenchmarkRequest,
  type DownloadRead,
  type DownloadsRead,
  type EmbeddingCatalogModel,
  type EmbeddingConfigRequest,
  type EmbeddingServiceStatus,
  type ServicePlanRead,
  type SwitchRead,
} from "@/services/embeddingService";

export const EMBEDDING_SERVICE_KEYS = {
  status: ["embedding-service", "status"] as const,
  catalog: ["embedding-service", "catalog"] as const,
  downloads: ["embedding-service", "downloads"] as const,
};

function noRetryOnUnavailable(count: number, e: unknown): boolean {
  if (e instanceof ApiError && (e.status === 404 || e.status === 403)) return false;
  return count < 1;
}

export function useEmbeddingStatus(enabled = true) {
  return useQuery<EmbeddingServiceStatus>({
    queryKey: EMBEDDING_SERVICE_KEYS.status,
    queryFn: getEmbeddingStatus,
    enabled,
    retry: noRetryOnUnavailable,
    staleTime: 15_000,
  });
}

export function useEmbeddingCatalog(enabled = true) {
  return useQuery<EmbeddingCatalogModel[], unknown>({
    queryKey: EMBEDDING_SERVICE_KEYS.catalog,
    queryFn: listEmbeddingCatalog,
    enabled,
    retry: noRetryOnUnavailable,
    staleTime: 60_000,
  });
}

/** Polls while a switch/download lifecycle is active; static otherwise. */
export function useEmbeddingDownloads(polling: boolean, enabled = true) {
  return useQuery<DownloadsRead>({
    queryKey: EMBEDDING_SERVICE_KEYS.downloads,
    queryFn: listEmbeddingDownloads,
    enabled,
    retry: noRetryOnUnavailable,
    staleTime: 5_000,
    refetchInterval: polling ? 2_000 : false,
  });
}

export function usePlanEmbeddingConfig() {
  return useMutation<ServicePlanRead, unknown, EmbeddingConfigRequest>({
    mutationFn: planEmbeddingConfig,
  });
}

export function useEmbeddingSwitchMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: EMBEDDING_SERVICE_KEYS.status });
    void qc.invalidateQueries({ queryKey: EMBEDDING_SERVICE_KEYS.downloads });
  };
  return {
    switchModel: useMutation<SwitchRead, unknown, { model_id: string; revision?: string | null }>({
      mutationFn: switchEmbeddingModel,
      onSuccess: invalidate,
    }),
    download: useMutation<DownloadRead, unknown, { model_id: string; revision?: string | null }>({
      mutationFn: downloadEmbeddingModel,
      onSuccess: invalidate,
    }),
  };
}

export function useBenchmarkEmbedding() {
  return useMutation<BenchmarkRead, Error, BenchmarkRequest>({ mutationFn: benchmarkEmbedding });
}
