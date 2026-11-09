"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  correctMemoryFact,
  createMemoryFact,
  deleteMemoryFact,
  isMemoryStatus,
  listMemoryFacts,
  recallPreview,
  type MemoryCreateInput,
  type MemoryListParams,
  type RecallPreviewInput,
} from "@/services/memory";

export const MEMORY_KEYS = {
  all: ["memory"] as const,
  facts: (params: MemoryListParams) => ["memory", "facts", params] as const,
};

function noRetry404(count: number, e: Error) {
  return isMemoryStatus(e, 404) ? false : count < 1;
}

export function useMemoryFacts(params: MemoryListParams, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: MEMORY_KEYS.facts(params),
    queryFn: () => listMemoryFacts(params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
    enabled: options?.enabled ?? true,
  });
}

export function useMemoryMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: MEMORY_KEYS.all });
  };
  return {
    create: useMutation({
      mutationFn: (body: MemoryCreateInput) => createMemoryFact(body),
      onSuccess: invalidate,
    }),
    correct: useMutation({
      mutationFn: ({ id, content }: { id: string; content: string }) =>
        correctMemoryFact(id, content),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: (id: string) => deleteMemoryFact(id),
      onSuccess: invalidate,
    }),
    // Recall-preview never mutates — no invalidation.
    preview: useMutation({
      mutationFn: (body: RecallPreviewInput) => recallPreview(body),
    }),
  };
}
