"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveToolApproval,
  bindToolCredential,
  createMcpServer,
  createTool,
  deleteMcpServer,
  deleteTool,
  discoverMcpServer,
  getMcpServer,
  getTool,
  isToolStatus,
  listMcpServers,
  listTools,
  patchMcpServer,
  patchTool,
  rejectToolApproval,
  testInvokeTool,
  type McpServerCreateInput,
  type ToolCreateInput,
  type ToolUpdateInput,
} from "@/services/tools";

export const TOOL_KEYS = {
  all: ["tools"] as const,
  list: (ownerOrgId?: string | null) => ["tools", "list", ownerOrgId ?? "personal"] as const,
  detail: (id: string) => ["tools", "detail", id] as const,
  mcp: (ownerOrgId?: string | null) => ["mcp-servers", "list", ownerOrgId ?? "personal"] as const,
  mcpDetail: (id: string) => ["mcp-servers", "detail", id] as const,
};

function noRetry404(count: number, e: Error) {
  return isToolStatus(e, 404) ? false : count < 1;
}

export function useTools(ownerOrgId?: string | null) {
  return useQuery({
    queryKey: TOOL_KEYS.list(ownerOrgId),
    queryFn: () => listTools({ owner_org_id: ownerOrgId ?? null }),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
  });
}

export function useTool(id: string | null) {
  return useQuery({
    queryKey: TOOL_KEYS.detail(id ?? ""),
    queryFn: () => getTool(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

export function useMcpServers(ownerOrgId?: string | null) {
  return useQuery({
    queryKey: TOOL_KEYS.mcp(ownerOrgId),
    queryFn: () => listMcpServers({ owner_org_id: ownerOrgId ?? null }),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: noRetry404,
  });
}

export function useMcpServer(id: string | null) {
  return useQuery({
    queryKey: TOOL_KEYS.mcpDetail(id ?? ""),
    queryFn: () => getMcpServer(id!),
    enabled: !!id,
    retry: noRetry404,
  });
}

export function useToolMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: TOOL_KEYS.all });
    void qc.invalidateQueries({ queryKey: ["mcp-servers"] });
  };
  return {
    create: useMutation({
      mutationFn: (body: ToolCreateInput) => createTool(body),
      onSuccess: invalidate,
    }),
    patch: useMutation({
      mutationFn: ({ id, body }: { id: string; body: ToolUpdateInput }) => patchTool(id, body),
      onSuccess: invalidate,
    }),
    remove: useMutation({ mutationFn: (id: string) => deleteTool(id), onSuccess: invalidate }),
    bindCredential: useMutation({
      mutationFn: ({ id, secret_id }: { id: string; secret_id: string }) =>
        bindToolCredential(id, secret_id),
      onSuccess: invalidate,
    }),
    testInvoke: useMutation({
      mutationFn: ({
        id,
        args,
        endpoint,
      }: {
        id: string;
        args?: Record<string, unknown>;
        endpoint?: string | null;
      }) => testInvokeTool(id, { args, endpoint }),
    }),
    approve: useMutation({
      mutationFn: ({ id, comment }: { id: string; comment?: string | null }) =>
        approveToolApproval(id, comment),
      onSuccess: invalidate,
    }),
    reject: useMutation({
      mutationFn: ({ id, comment }: { id: string; comment?: string | null }) =>
        rejectToolApproval(id, comment),
      onSuccess: invalidate,
    }),
    createServer: useMutation({
      mutationFn: (body: McpServerCreateInput) => createMcpServer(body),
      onSuccess: invalidate,
    }),
    patchServer: useMutation({
      mutationFn: ({
        id,
        body,
      }: {
        id: string;
        body: { name?: string; base_url?: string; timeout_s?: number };
      }) => patchMcpServer(id, body),
      onSuccess: invalidate,
    }),
    removeServer: useMutation({
      mutationFn: (id: string) => deleteMcpServer(id),
      onSuccess: invalidate,
    }),
    discover: useMutation({
      mutationFn: (id: string) => discoverMcpServer(id),
    }),
  };
}
