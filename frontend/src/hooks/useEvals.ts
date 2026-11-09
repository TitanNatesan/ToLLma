"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEvalItem,
  addEvalItemsBulk,
  compareEvalRuns,
  createEvalDataset,
  getEvalDataset,
  getEvalRun,
  getEvalRunFailures,
  getEvalRunResults,
  isEvalRunTerminal,
  isEvalStatus,
  listEvalDatasets,
  listEvalItems,
  listEvalRuns,
  startEvalRun,
  type EvalItemInput,
  type EvalRunCreateInput,
} from "@/services/evals";

export const EVAL_KEYS = {
  all: ["evals"] as const,
  datasets: ["evals", "datasets"] as const,
  dataset: (datasetId: string) => ["evals", "dataset", datasetId] as const,
  items: (datasetId: string) => ["evals", "items", datasetId] as const,
  runs: (datasetId: string) => ["evals", "runs", datasetId] as const,
  run: (runId: string) => ["evals", "run", runId] as const,
  results: (runId: string) => ["evals", "results", runId] as const,
  failures: (runId: string) => ["evals", "failures", runId] as const,
  compare: (baseId: string, candidateId: string) => ["evals", "compare", baseId, candidateId] as const,
};

function noRetry404(count: number, e: Error) {
  return isEvalStatus(e, 404) ? false : count < 1;
}

export function useEvalDataset(datasetId: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.dataset(datasetId ?? ""),
    queryFn: () => getEvalDataset(datasetId!),
    enabled: !!datasetId,
    retry: noRetry404,
  });
}

export function useEvalDatasets(options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: EVAL_KEYS.datasets,
    queryFn: () => listEvalDatasets(),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
    enabled: options?.enabled ?? true,
  });
}

export function useEvalItems(datasetId: string | null, opts?: { org_id?: string | null }) {
  return useQuery({
    queryKey: EVAL_KEYS.items(datasetId ?? ""),
    queryFn: () => listEvalItems(datasetId!, { org_id: opts?.org_id ?? null }),
    enabled: !!datasetId,
    retry: noRetry404,
  });
}

export function useEvalRuns(datasetId: string | null, opts?: { org_id?: string | null }) {
  return useQuery({
    queryKey: EVAL_KEYS.runs(datasetId ?? ""),
    queryFn: () => listEvalRuns(datasetId!, { org_id: opts?.org_id ?? null }),
    enabled: !!datasetId,
    refetchInterval: 5000,
    retry: noRetry404,
  });
}

/** Run read: polls while queued/running, stops at succeeded/failed. */
export function useEvalRun(runId: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.run(runId ?? ""),
    queryFn: () => getEvalRun(runId!),
    enabled: !!runId,
    retry: noRetry404,
    refetchInterval: (query) => (isEvalRunTerminal(query.state.data?.status) ? false : 3000),
  });
}

/** Per-item case results for comparison + failure drill-down. */
export function useEvalRunResults(runId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.results(runId ?? ""),
    queryFn: () => getEvalRunResults(runId!, orgId),
    enabled: !!runId,
    retry: noRetry404,
  });
}

/** Failure analysis for a run (error-code histogram + examples). */
export function useEvalRunFailures(runId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.failures(runId ?? ""),
    queryFn: () => getEvalRunFailures(runId!, orgId),
    enabled: !!runId,
    retry: noRetry404,
  });
}

/** Compare two runs (base vs candidate). Fetches when both ids are set. */
export function useEvalCompare(baseId: string | null, candidateId: string | null, orgId?: string | null) {
  const enabled = !!baseId && !!candidateId && baseId !== candidateId;
  return useQuery({
    queryKey: EVAL_KEYS.compare(baseId ?? "", candidateId ?? ""),
    queryFn: () => compareEvalRuns(baseId!, candidateId!, orgId),
    enabled,
    retry: noRetry404,
  });
}

export function useEvalMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: EVAL_KEYS.all });
  };
  return {
    createDataset: useMutation({
      mutationFn: (body: { name: string; owner_org_id?: string | null }) =>
        createEvalDataset(body),
      onSuccess: invalidate,
    }),
    addItem: useMutation({
      mutationFn: ({ datasetId, body }: { datasetId: string; body: EvalItemInput }) =>
        addEvalItem(datasetId, body),
      onSuccess: invalidate,
    }),
    addItemsBulk: useMutation({
      mutationFn: ({ datasetId, items }: { datasetId: string; items: EvalItemInput[] }) =>
        addEvalItemsBulk(datasetId, items),
      onSuccess: invalidate,
    }),
    startRun: useMutation({
      mutationFn: ({ datasetId, body }: { datasetId: string; body: EvalRunCreateInput }) =>
        startEvalRun(datasetId, body),
      onSuccess: invalidate,
    }),
  };
}
