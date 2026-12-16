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

/** Every key carries the org scope (null = personal) so caches never bleed. */
export const EVAL_KEYS = {
  all: ["evals"] as const,
  datasets: (orgId?: string | null) => ["evals", "datasets", orgId ?? null] as const,
  dataset: (datasetId: string, orgId?: string | null) =>
    ["evals", "dataset", orgId ?? null, datasetId] as const,
  items: (datasetId: string, orgId?: string | null) =>
    ["evals", "items", orgId ?? null, datasetId] as const,
  runs: (datasetId: string, orgId?: string | null) =>
    ["evals", "runs", orgId ?? null, datasetId] as const,
  run: (runId: string, orgId?: string | null) => ["evals", "run", orgId ?? null, runId] as const,
  results: (runId: string, orgId?: string | null) =>
    ["evals", "results", orgId ?? null, runId] as const,
  failures: (runId: string, orgId?: string | null) =>
    ["evals", "failures", orgId ?? null, runId] as const,
  compare: (baseId: string, candidateId: string, orgId?: string | null) =>
    ["evals", "compare", orgId ?? null, baseId, candidateId] as const,
};

function noRetry404(count: number, e: Error) {
  return isEvalStatus(e, 404) ? false : count < 1;
}

export function useEvalDataset(datasetId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.dataset(datasetId ?? "", orgId),
    queryFn: () => getEvalDataset(datasetId!, orgId),
    enabled: !!datasetId,
    retry: noRetry404,
  });
}

export function useEvalDatasets(options?: { enabled?: boolean; org_id?: string | null }) {
  return useQuery({
    queryKey: EVAL_KEYS.datasets(options?.org_id),
    queryFn: () => listEvalDatasets({ org_id: options?.org_id ?? null }),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
    enabled: options?.enabled ?? true,
  });
}

export function useEvalItems(datasetId: string | null, opts?: { org_id?: string | null }) {
  return useQuery({
    queryKey: EVAL_KEYS.items(datasetId ?? "", opts?.org_id),
    queryFn: () => listEvalItems(datasetId!, { org_id: opts?.org_id ?? null }),
    enabled: !!datasetId,
    retry: noRetry404,
  });
}

export function useEvalRuns(datasetId: string | null, opts?: { org_id?: string | null }) {
  return useQuery({
    queryKey: EVAL_KEYS.runs(datasetId ?? "", opts?.org_id),
    queryFn: () => listEvalRuns(datasetId!, { org_id: opts?.org_id ?? null }),
    enabled: !!datasetId,
    refetchInterval: 5000,
    retry: noRetry404,
  });
}

/** Run read: polls while queued/running, stops at succeeded/failed/partial. */
export function useEvalRun(runId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.run(runId ?? "", orgId),
    queryFn: () => getEvalRun(runId!, orgId),
    enabled: !!runId,
    retry: noRetry404,
    refetchInterval: (query) => (isEvalRunTerminal(query.state.data?.status) ? false : 3000),
  });
}

/** Per-item case results for comparison + failure drill-down. */
export function useEvalRunResults(runId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.results(runId ?? "", orgId),
    queryFn: () => getEvalRunResults(runId!, orgId),
    enabled: !!runId,
    retry: noRetry404,
  });
}

/** Failure analysis for a run (error-code histogram + examples). */
export function useEvalRunFailures(runId: string | null, orgId?: string | null) {
  return useQuery({
    queryKey: EVAL_KEYS.failures(runId ?? "", orgId),
    queryFn: () => getEvalRunFailures(runId!, orgId),
    enabled: !!runId,
    retry: noRetry404,
  });
}

/** Compare two runs (base vs candidate). Fetches when both ids are set. */
export function useEvalCompare(baseId: string | null, candidateId: string | null, orgId?: string | null) {
  const enabled = !!baseId && !!candidateId && baseId !== candidateId;
  return useQuery({
    queryKey: EVAL_KEYS.compare(baseId ?? "", candidateId ?? "", orgId),
    queryFn: () => compareEvalRuns(baseId!, candidateId!, orgId),
    enabled,
    retry: noRetry404,
  });
}

export function useEvalMutations(orgId?: string | null) {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: EVAL_KEYS.all });
  };
  const scope = (override?: string | null) => override ?? orgId ?? null;
  return {
    createDataset: useMutation({
      mutationFn: (body: { name: string; owner_org_id?: string | null }) =>
        createEvalDataset(body),
      onSuccess: invalidate,
    }),
    addItem: useMutation({
      mutationFn: ({
        datasetId,
        body,
        org_id,
      }: {
        datasetId: string;
        body: EvalItemInput;
        org_id?: string | null;
      }) => addEvalItem(datasetId, body, scope(org_id)),
      onSuccess: invalidate,
    }),
    addItemsBulk: useMutation({
      mutationFn: ({
        datasetId,
        items,
        org_id,
      }: {
        datasetId: string;
        items: EvalItemInput[];
        org_id?: string | null;
      }) => addEvalItemsBulk(datasetId, items, scope(org_id)),
      onSuccess: invalidate,
    }),
    startRun: useMutation({
      mutationFn: ({
        datasetId,
        body,
        org_id,
      }: {
        datasetId: string;
        body: EvalRunCreateInput;
        org_id?: string | null;
      }) => startEvalRun(datasetId, body, scope(org_id)),
      onSuccess: invalidate,
    }),
  };
}
