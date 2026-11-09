"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createKb,
  cutoverEmbeddingMigration,
  deleteKb,
  deleteKbDocument,
  getEmbeddingMigration,
  getIngestJob,
  getKb,
  isIngestTerminal,
  isKbStatus,
  listKbDocuments,
  listKbs,
  reindexKbDocument,
  retireEmbeddingMigration,
  retrieveTest,
  rollbackEmbeddingMigration,
  startEmbeddingMigration,
  updateKb,
  type DocumentListParams,
  type KbCreateInput,
  type KbListParams,
  type KbUpdateInput,
} from "@/services/knowledge";

export const KB_KEYS = {
  all: ["kb"] as const,
  list: (params: KbListParams) => ["kb", "list", params] as const,
  detail: (id: string) => ["kb", "detail", id] as const,
  documents: (id: string, params: DocumentListParams) => ["kb", "documents", id, params] as const,
  migration: (id: string) => ["kb", "migration", id] as const,
  job: (jobId: string) => ["kb", "job", jobId] as const,
};

/** KB list: always fresh; 404 (backend not live / oracle-hidden) never retries. */
export function useKbs(params: KbListParams = {}, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: KB_KEYS.list(params),
    queryFn: () => listKbs(params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: (count, e) => (isKbStatus(e, 404) ? false : count < 1),
    enabled: options?.enabled ?? true,
  });
}

export function useKb(id: string | null) {
  return useQuery({
    queryKey: KB_KEYS.detail(id ?? ""),
    queryFn: () => getKb(id!),
    enabled: !!id,
    retry: (count, e) => (isKbStatus(e, 404) ? false : count < 1),
  });
}

export function useKbDocuments(kbId: string | null, params: DocumentListParams = {}) {
  return useQuery({
    queryKey: KB_KEYS.documents(kbId ?? "", params),
    queryFn: () => listKbDocuments(kbId!, params),
    enabled: !!kbId,
    retry: (count, e) => (isKbStatus(e, 404) ? false : count < 1),
  });
}

export function useEmbeddingMigration(kbId: string | null) {
  return useQuery({
    queryKey: KB_KEYS.migration(kbId ?? ""),
    queryFn: () => getEmbeddingMigration(kbId!),
    enabled: !!kbId,
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return state === "in_progress" || state === "validated" ? 3000 : false;
    },
    retry: (count, e) => (isKbStatus(e, 404) ? false : count < 1),
  });
}

/** Ingest-job status: polls while non-terminal, stops at done/failed. */
export function useIngestJob(jobId: string | null) {
  return useQuery({
    queryKey: KB_KEYS.job(jobId ?? ""),
    queryFn: () => getIngestJob(jobId!),
    enabled: !!jobId,
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      if (!state) return 2000;
      return isIngestTerminal(state) ? false : 2000;
    },
    retry: (count, e) => (isKbStatus(e, 404) ? false : count < 1),
  });
}

export function useKbMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: KB_KEYS.all });
  };
  return {
    create: useMutation({
      mutationFn: (body: KbCreateInput) => createKb(body),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: ({ id, body }: { id: string; body: KbUpdateInput }) => updateKb(id, body),
      onSuccess: invalidate,
    }),
    remove: useMutation({ mutationFn: (id: string) => deleteKb(id), onSuccess: invalidate }),
    reindex: useMutation({
      mutationFn: ({ kbId, docId }: { kbId: string; docId: string }) =>
        reindexKbDocument(kbId, docId),
      onSuccess: invalidate,
    }),
    removeDocument: useMutation({
      mutationFn: ({ kbId, docId }: { kbId: string; docId: string }) =>
        deleteKbDocument(kbId, docId),
      onSuccess: invalidate,
    }),
    startMigration: useMutation({
      mutationFn: ({ kbId, to_model_id }: { kbId: string; to_model_id: string }) =>
        startEmbeddingMigration(kbId, to_model_id),
      onSuccess: invalidate,
    }),
    cutover: useMutation({
      mutationFn: (kbId: string) => cutoverEmbeddingMigration(kbId),
      onSuccess: invalidate,
    }),
    rollback: useMutation({
      mutationFn: (kbId: string) => rollbackEmbeddingMigration(kbId),
      onSuccess: invalidate,
    }),
    retire: useMutation({
      mutationFn: (kbId: string) => retireEmbeddingMigration(kbId),
      onSuccess: invalidate,
    }),
    // Retrieve-test never mutates KB state — no invalidation.
    retrieve: useMutation({
      mutationFn: ({
        kbId,
        query,
        top_k,
        score_threshold,
      }: {
        kbId: string;
        query: string;
        top_k?: number;
        score_threshold?: number;
      }) => retrieveTest(kbId, { query, top_k, score_threshold }),
    }),
  };
}
