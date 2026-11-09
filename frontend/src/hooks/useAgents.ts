"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  archiveAgentVersion,
  createAgent,
  createAgentGrant,
  createAgentVersion,
  createSecret,
  deleteAgent,
  deleteAgentGrant,
  deleteSecret,
  getAgent,
  getSecret,
  isAgentStatus,
  listAgentGrants,
  listAgentRuns,
  listAgents,
  listAgentVersions,
  listSecretAccessEvents,
  listSecrets,
  patchSecret,
  publishAgentVersion,
  rollbackAgentVersion,
  rotateSecret,
  updateAgent,
  type AgentCreateInput,
  type AgentGrantCreateInput,
  type AgentListParams,
  type AgentUpdateInput,
  type AgentVersionCreateInput,
  type SecretCreateInput,
} from "@/services/agents";
import {
  approveRunApproval,
  cancelAgentRun,
  isAgentRunStatus,
  listRunApprovals,
  listAgentRunStepsOut,
  getAgentRunOut,
  rejectRunApproval,
  testInvokeAgent,
  type AgentRunApproval,
  type AgentRunOut,
  type AgentRunStep,
  type TestInvokeInput,
} from "@/services/agentRuns";

export const AGENT_KEYS = {
  all: ["agents"] as const,
  list: (params: AgentListParams) => ["agents", "list", params] as const,
  detail: (id: string) => ["agents", "detail", id] as const,
  versions: (id: string) => ["agents", "versions", id] as const,
  grants: (id: string) => ["agents", "grants", id] as const,
  runs: (id: string, status?: string) => ["agents", "runs", id, status ?? "all"] as const,
  run: (runId: string) => ["agents", "run", runId] as const,
  steps: (runId: string) => ["agents", "steps", runId] as const,
  runOut: (runId: string) => ["agent-runs", "run", runId] as const,
  runStepsOut: (runId: string) => ["agent-runs", "steps", runId] as const,
  approvals: (runId: string) => ["agent-runs", "approvals", runId] as const,
  secrets: (ownerOrgId?: string | null) => ["secrets", "list", ownerOrgId ?? "personal"] as const,
  secret: (id: string) => ["secrets", "detail", id] as const,
  secretEvents: (id: string) => ["secrets", "events", id] as const,
};

function noRetry404(count: number, e: Error) {
  return isAgentStatus(e, 404) || isAgentRunStatus(e, 404) ? false : count < 1;
}

/** Agent list: always fresh; 404 (backend not live / oracle-hidden) never retries. */
export function useAgents(params: AgentListParams = {}, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: AGENT_KEYS.list(params),
    queryFn: () => listAgents(params),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
    enabled: options?.enabled ?? true,
  });
}

export function useAgent(id: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.detail(id ?? ""),
    queryFn: () => getAgent(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

export function useAgentVersions(id: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.versions(id ?? ""),
    queryFn: () => listAgentVersions(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

export function useAgentGrants(id: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.grants(id ?? ""),
    queryFn: () => listAgentGrants(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

/** Inspector runs for one agent; `status` narrows server-side (e.g. awaiting_approval). */
export function useAgentRuns(
  id: string | null,
  opts?: { status?: string; refetchInterval?: number | false },
) {
  return useQuery({
    queryKey: AGENT_KEYS.runs(id ?? "", opts?.status),
    queryFn: () => listAgentRuns(id!, { status: opts?.status }),
    enabled: !!id,
    retry: noRetry404,
    refetchInterval: opts?.refetchInterval ?? false,
    refetchOnWindowFocus: true,
  });
}

/** Live run read via the agent-runs router (status, tokens, error).
 *  `poll` keeps refetching while it returns true (inline closure keeps the
 *  query's data type intact — same pattern as useKnowledge). */
export function useAgentRunOut(
  runId: string | null,
  poll?: (data: AgentRunOut | undefined) => boolean,
) {
  return useQuery({
    queryKey: AGENT_KEYS.runOut(runId ?? ""),
    queryFn: () => getAgentRunOut(runId!),
    enabled: !!runId,
    retry: noRetry404,
    refetchInterval: (query) => (poll?.(query.state.data) ? 2000 : false),
  });
}

export function useAgentRunStepsOut(
  runId: string | null,
  poll?: (data: AgentRunStep[] | undefined) => boolean,
) {
  return useQuery({
    queryKey: AGENT_KEYS.runStepsOut(runId ?? ""),
    queryFn: () => listAgentRunStepsOut(runId!),
    enabled: !!runId,
    retry: noRetry404,
    refetchInterval: (query) => (poll?.(query.state.data) ? 2000 : false),
  });
}

export function useRunApprovals(runId: string | null, refetchInterval?: number | false) {
  return useQuery({
    queryKey: AGENT_KEYS.approvals(runId ?? ""),
    queryFn: () => listRunApprovals(runId!),
    enabled: !!runId,
    retry: noRetry404,
    refetchInterval: refetchInterval ?? false,
  });
}

// --- secrets ---------------------------------------------------------------

export function useSecrets(ownerOrgId?: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.secrets(ownerOrgId),
    queryFn: () => listSecrets({ owner_org_id: ownerOrgId ?? null }),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
  });
}

export function useSecret(id: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.secret(id ?? ""),
    queryFn: () => getSecret(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

export function useSecretAccessEvents(id: string | null) {
  return useQuery({
    queryKey: AGENT_KEYS.secretEvents(id ?? ""),
    queryFn: () => listSecretAccessEvents(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

// --- mutations ---------------------------------------------------------------

export function useAgentMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: AGENT_KEYS.all });
    void qc.invalidateQueries({ queryKey: ["agent-runs"] });
  };
  return {
    create: useMutation({
      mutationFn: (body: AgentCreateInput) => createAgent(body),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: ({ id, body }: { id: string; body: AgentUpdateInput }) => updateAgent(id, body),
      onSuccess: invalidate,
    }),
    remove: useMutation({ mutationFn: (id: string) => deleteAgent(id), onSuccess: invalidate }),
    version: useMutation({
      mutationFn: ({ id, body }: { id: string; body: AgentVersionCreateInput }) =>
        createAgentVersion(id, body),
      onSuccess: invalidate,
    }),
    publish: useMutation({
      mutationFn: ({ id, version_no }: { id: string; version_no: number }) =>
        publishAgentVersion(id, version_no),
      onSuccess: invalidate,
    }),
    rollback: useMutation({
      mutationFn: ({ id, version_no }: { id: string; version_no: number }) =>
        rollbackAgentVersion(id, version_no),
      onSuccess: invalidate,
    }),
    archive: useMutation({
      mutationFn: ({ id, version_no }: { id: string; version_no: number }) =>
        archiveAgentVersion(id, version_no),
      onSuccess: invalidate,
    }),
    grant: useMutation({
      mutationFn: ({ id, body }: { id: string; body: AgentGrantCreateInput }) =>
        createAgentGrant(id, body),
      onSuccess: invalidate,
    }),
    ungrant: useMutation({
      mutationFn: ({ id, grantId }: { id: string; grantId: string }) =>
        deleteAgentGrant(id, grantId),
      onSuccess: invalidate,
    }),
    testInvoke: useMutation({
      mutationFn: (body: TestInvokeInput) => testInvokeAgent(body),
      onSuccess: () => {
        void qc.invalidateQueries({ queryKey: AGENT_KEYS.all });
        void qc.invalidateQueries({ queryKey: ["agent-runs"] });
      },
    }),
    cancelRun: useMutation({
      mutationFn: (runId: string) => cancelAgentRun(runId),
      onSuccess: invalidate,
    }),
    approve: useMutation({
      mutationFn: ({ id, comment }: { id: string; comment?: string | null }) =>
        approveRunApproval(id, comment),
      onSuccess: invalidate,
    }),
    reject: useMutation({
      mutationFn: ({ id, comment }: { id: string; comment?: string | null }) =>
        rejectRunApproval(id, comment),
      onSuccess: invalidate,
    }),
  };
}

export function useSecretMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["secrets"] });
  };
  return {
    create: useMutation({
      mutationFn: (body: SecretCreateInput) => createSecret(body),
      onSuccess: invalidate,
    }),
    patch: useMutation({
      mutationFn: ({ id, body }: { id: string; body: { name?: string; expires_at?: string | null } }) =>
        patchSecret(id, body),
      onSuccess: invalidate,
    }),
    remove: useMutation({ mutationFn: (id: string) => deleteSecret(id), onSuccess: invalidate }),
    rotate: useMutation({
      mutationFn: ({ id, material }: { id: string; material: string }) => rotateSecret(id, material),
      onSuccess: invalidate,
    }),
  };
}
