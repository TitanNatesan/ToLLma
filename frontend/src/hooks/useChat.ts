"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";
import {
  createConversation,
  deleteConversation,
  getConversation,
  getUsage,
  listConversationPage,
  pinConversation,
  renameConversation,
} from "@/services/api";
import { useChatStore } from "@/store/chat";
import { toastApiError } from "@/lib/errors";

/**
 * Single-page conversation read for non-scrolling surfaces (command palette).
 * The infinite feed below is canonical for the sidebar; both ride the same
 * cursor-paged endpoint so there is exactly one list shape. Dedupe by id —
 * search refetch races can overlap pages.
 */
export function useConversations(search: string) {
  return useQuery({
    queryKey: ["conversations", search],
    queryFn: async () => (await listConversationPage(search || undefined, { limit: 50 })).items,
    select: (items) => {
      const seen = new Set<string>();
      return items.filter((c) => (seen.has(c.id) ? false : (seen.add(c.id), true)));
    },
  });
}

const CONVERSATION_PAGE_LIMIT = 20;

/** Cursor-paged conversation feed for infinite scroll. The backend may not
 * paginate yet (bare array → single page, no next); the shape tolerates both.
 * Search/workspace changes reset via the query key. */
export function useConversationsInfinite(search: string) {
  return useInfiniteQuery({
    queryKey: ["conversations", "infinite", search],
    queryFn: ({ pageParam }: { pageParam?: string }) =>
      listConversationPage(search || undefined, { limit: CONVERSATION_PAGE_LIMIT, cursor: pageParam }),
    getNextPageParam: (last) => last.nextCursor ?? undefined,
    initialPageParam: undefined as string | undefined,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

// Paused while streaming: the id-change fetch could otherwise resolve after the
// post-stream refresh and overwrite fresh messages with stale empties.
export function useConversation(id: string | null) {
  const streaming = useChatStore((s) => s.streaming);
  return useQuery({
    queryKey: ["conversation", id],
    queryFn: () => getConversation(id as string),
    enabled: !!id && !streaming,
    retry: (count, error) => {
      const status = (error as { status?: number }).status;
      if (status === 404 || status === 422) return false;
      return count < 2;
    },
  });
}

export function useUsage(id: string | null) {
  const streaming = useChatStore((s) => s.streaming);
  return useQuery({
    queryKey: ["usage", id],
    queryFn: () => getUsage(id as string),
    enabled: !!id && !streaming,
  });
}

/**
 * Post-delete cache settlement (E2E-APP-003). The deleted conversation's own
 * detail/usage rows are evicted outright (refetching them could only 404),
 * and the list invalidation is AWAITED so callers that already
 * `await mutateAsync` report success only after the list re-fetched without
 * the row — invalidate/refetch, no optimistic lie, no reload resurrection.
 */
export async function refreshAfterConversationDelete(qc: QueryClient, id: string): Promise<void> {
  qc.removeQueries({ queryKey: ["conversation", id] });
  qc.removeQueries({ queryKey: ["usage", id] });
  await qc.invalidateQueries({ queryKey: ["conversations"] });
}

export function useConversationMutations() {
  const qc = useQueryClient();
  const invalidateLists = () => void qc.invalidateQueries({ queryKey: ["conversations"] });
  const onUserError = (title: string) => (e: unknown) => {
    toastApiError(e, { title });
  };
  return {
    create: useMutation({
      mutationFn: createConversation,
      onSuccess: invalidateLists,
      onError: onUserError("Create failed"),
    }),
    rename: useMutation({
      mutationFn: ({ id, title }: { id: string; title: string }) => renameConversation(id, title),
      onSuccess: (_d, v) => {
        invalidateLists();
        void qc.invalidateQueries({ queryKey: ["conversation", v.id] });
      },
      onError: onUserError("Rename failed"),
    }),
    pin: useMutation({
      mutationFn: ({ id, pinned }: { id: string; pinned: boolean }) => pinConversation(id, pinned),
      onSuccess: (_d, v) => {
        invalidateLists();
        void qc.invalidateQueries({ queryKey: ["conversation", v.id] });
      },
      onError: onUserError("Pin failed"),
    }),
    remove: useMutation({
      mutationFn: deleteConversation,
      onSuccess: (_d, id) => refreshAfterConversationDelete(qc, id),
      onError: onUserError("Delete failed"),
    }),
    refresh: (id: string | null) => {
      if (!id) return;
      void qc.invalidateQueries({ queryKey: ["conversation", id] });
      void qc.invalidateQueries({ queryKey: ["usage", id] });
      invalidateLists();
    },
  };
}
