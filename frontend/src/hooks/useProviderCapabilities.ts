"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ApiError } from "@/services/api";
import {
  getEmbeddingDefault,
  isCapabilityUnavailable,
  listEmbeddingModels,
  testEmbeddingModel,
} from "@/services/providerCapabilities";

export const CAPABILITY_KEYS = {
  embeddingModels: ["embedding-models"] as const,
  embeddingDefault: ["embedding-models", "default"] as const,
};

function noRetryOnUnavailable(count: number, e: unknown): boolean {
  if (e instanceof ApiError && (e.status === 404 || e.status === 403)) return false;
  return count < 1;
}

/** Platform-global registry; list + default run in parallel, never chained. */
export function useEmbeddingModels(enabled = true) {
  return useQuery({
    queryKey: CAPABILITY_KEYS.embeddingModels,
    queryFn: listEmbeddingModels,
    enabled,
    retry: noRetryOnUnavailable,
    staleTime: 30_000,
  });
}

export function useEmbeddingDefault(enabled = true) {
  return useQuery({
    queryKey: CAPABILITY_KEYS.embeddingDefault,
    queryFn: getEmbeddingDefault,
    enabled,
    retry: noRetryOnUnavailable,
    staleTime: 30_000,
  });
}

/** Session-authed probe for any active user (no invalidation: read-only). */
export function useTestEmbedding() {
  return useMutation({
    mutationFn: ({ modelKey, text }: { modelKey: string; text?: string }) =>
      testEmbeddingModel(modelKey, text),
  });
}

export { isCapabilityUnavailable };
