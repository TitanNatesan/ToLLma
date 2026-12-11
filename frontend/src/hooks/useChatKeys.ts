"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { listChatKeys, listChatKeyModels } from "@/services/api";
import type { ChatKey, ChatKeyModel } from "@/types";
import { useMemo } from "react";

/** Eligible keys for the session user (personal live + assigned org keys).
 *  Refetches on window focus (same pattern as the key console): a denial or
 *  limit change fixed elsewhere is visible as soon as the user returns. */
export function useChatKeys() {
  return useQuery({
    queryKey: ["chat-keys"],
    queryFn: listChatKeys,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
}

export interface KeyModelsEntry {
  key: ChatKey;
  /** Undefined while this key's models are still loading. */
  models: ChatKeyModel[] | undefined;
  pending: boolean;
  error: boolean;
}

/**
 * Models for every key at once (same per-key query keys as
 * useChatKeyModels, so caches are shared, not duplicated). Powers the
 * unified key-grouped model dropdown: no separate key picker needed.
 */
export function useAllChatKeyModels(keys: ChatKey[] | undefined) {
  const list = useMemo(() => keys ?? [], [keys]);
  // `combine` runs through the observer's replaceEqualDeep, so the entries
  // array keeps its identity while no key's models change. That stability is
  // what lets one hoisted query feed memoized consumers (message rows).
  const entries = useQueries({
    queries: list.map((k) => ({
      queryKey: ["chat-key-models", k.id],
      queryFn: () => listChatKeyModels(k.id),
      staleTime: 30_000,
      refetchOnWindowFocus: true,
    })),
    combine: (results): KeyModelsEntry[] =>
      results.map((r, i) => ({
        key: list[i],
        models: r.data,
        pending: r.isPending,
        error: r.isError,
      })),
  });
  return useMemo(
    () => ({ entries, isPending: entries.some((e) => e.pending) }),
    [entries],
  );
}
