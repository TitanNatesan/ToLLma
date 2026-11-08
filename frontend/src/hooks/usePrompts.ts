"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  comparePromptVersions,
  createPrompt,
  createPromptVersion,
  deletePrompt,
  getPrompt,
  isPromptStatus,
  listPromptVersions,
  listPrompts,
  publishPromptVersion,
  renderPrompt,
  testPrompt,
  updatePrompt,
  type PromptCreateInput,
  type PromptListParams,
  type PromptUpdateInput,
  type PromptVersionCreateInput,
} from "@/services/prompts";

export const PROMPTS_KEYS = {
  all: ["prompts"] as const,
  list: (params: PromptListParams) => ["prompts", "list", params] as const,
  detail: (id: string) => ["prompts", "detail", id] as const,
  versions: (id: string) => ["prompts", "versions", id] as const,
};

/** Template list: always fresh; 404 (backend not live / oracle-hidden) never retries. */
export function usePrompts(params: PromptListParams, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: PROMPTS_KEYS.list(params),
    queryFn: () => listPrompts(params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: (count, e) => (isPromptStatus(e, 404) ? false : count < 1),
    enabled: options?.enabled ?? true,
  });
}

export function usePrompt(id: string | null) {
  return useQuery({
    queryKey: PROMPTS_KEYS.detail(id ?? ""),
    queryFn: () => getPrompt(id!),
    enabled: !!id,
    retry: (count, e) => (isPromptStatus(e, 404) ? false : count < 1),
  });
}

export function usePromptVersions(id: string | null) {
  return useQuery({
    queryKey: PROMPTS_KEYS.versions(id ?? ""),
    queryFn: () => listPromptVersions(id!),
    enabled: !!id,
    retry: (count, e) => (isPromptStatus(e, 404) ? false : count < 1),
  });
}

export function usePromptMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: PROMPTS_KEYS.all });
  };
  return {
    create: useMutation({
      mutationFn: (body: PromptCreateInput) => createPrompt(body),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: ({ id, body }: { id: string; body: PromptUpdateInput }) => updatePrompt(id, body),
      onSuccess: invalidate,
    }),
    remove: useMutation({ mutationFn: (id: string) => deletePrompt(id), onSuccess: invalidate }),
    version: useMutation({
      mutationFn: ({ id, body }: { id: string; body: PromptVersionCreateInput }) =>
        createPromptVersion(id, body),
      onSuccess: invalidate,
    }),
    publish: useMutation({
      mutationFn: ({ id, version_no }: { id: string; version_no: number }) =>
        publishPromptVersion(id, version_no),
      onSuccess: invalidate,
    }),
    // Playground calls never mutate template state — no invalidation.
    render: useMutation({
      mutationFn: ({
        id,
        version_no,
        variables,
      }: {
        id: string;
        version_no?: number;
        variables: Record<string, string>;
      }) => renderPrompt(id, { version_no, variables }),
    }),
    test: useMutation({
      mutationFn: ({
        id,
        version_no,
        variables,
        model_id,
      }: {
        id: string;
        version_no?: number;
        variables?: Record<string, string>;
        model_id?: string;
      }) => testPrompt(id, { version_no, variables, model_id }),
    }),
    compare: useMutation({
      mutationFn: ({
        id,
        a_version_no,
        b_version_no,
        variables,
        model_id,
      }: {
        id: string;
        a_version_no: number;
        b_version_no: number;
        variables?: Record<string, string>;
        model_id?: string;
      }) => comparePromptVersions(id, { a_version_no, b_version_no, variables, model_id }),
    }),
  };
}
