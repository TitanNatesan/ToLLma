import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InfiniteQueryObserver, QueryClient } from "@tanstack/react-query";
import { refreshAfterConversationDelete } from "../useChat";

// E2E-APP-003: the manage view reported delete success but the row resurrected
// after reload (backend DELETE verified working via API). The settlement path
// below is the contract: the deleted conversation's own detail/usage rows are
// evicted outright, and the list refetch is awaited — success is reported
// only after the list re-fetched without the row (no optimistic lie).

const LIST_KEY = ["conversations", "infinite", ""] as const;

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("refreshAfterConversationDelete", () => {
  it("evicts the deleted detail rows and refetches the list without the row", async () => {
    const qc = new QueryClient();
    try {
      const gone = "conv-gone";
      const kept = "conv-kept";
      // Backend truth post-DELETE (the UI already got its 204 before this runs).
      let backendRows = [{ id: kept }];
      let fetches = 0;
      const observer = new InfiniteQueryObserver<{ items: Array<{ id: string }>; nextCursor: null }>(qc, {
        queryKey: [...LIST_KEY],
        queryFn: async () => {
          fetches += 1;
          return { items: [...backendRows], nextCursor: null };
        },
        getNextPageParam: (last) => last.nextCursor ?? undefined,
        initialPageParam: undefined as unknown as string,
        staleTime: 0,
      });
      const unsub = observer.subscribe(() => {});
      try {
        // Stale pre-delete page still lists the doomed row, plus its detail rows.
        qc.setQueryData(LIST_KEY, {
          pages: [{ items: [{ id: kept }, { id: gone }], nextCursor: null }],
          pageParams: [undefined],
        });
        qc.setQueryData(["conversation", gone], { id: gone, title: "doomed" });
        qc.setQueryData(["usage", gone], { total_tokens: 5 });
        qc.setQueryData(["unrelated"], { keep: true });
        const fetchesBefore = fetches;

        await refreshAfterConversationDelete(qc, gone);

        // Detail ghost evicted outright — it can never resurrect in-session,
        // and refetching it could only 404.
        expect(qc.getQueryData(["conversation", gone])).toBeUndefined();
        expect(qc.getQueryData(["usage", gone])).toBeUndefined();
        // The list refetch settled (awaited, not fire-and-forget) with truth.
        expect(fetches).toBeGreaterThan(fetchesBefore);
        const pages = (
          qc.getQueryData(LIST_KEY) as { pages: Array<{ items: Array<{ id: string }> }> }
        ).pages.flatMap((p) => p.items);
        expect(pages.map((c) => c.id)).toEqual([kept]);
        // Nothing else disturbed.
        expect(qc.getQueryData(["unrelated"])).toEqual({ keep: true });
      } finally {
        unsub();
      }
    } finally {
      qc.clear();
    }
  });

  it("is a safe no-op when nothing is cached (cold detail, unmounted list)", async () => {
    const qc = new QueryClient();
    try {
      await expect(refreshAfterConversationDelete(qc, "conv-missing")).resolves.toBeUndefined();
      expect(qc.getQueryData(["conversation", "conv-missing"])).toBeUndefined();
    } finally {
      qc.clear();
    }
  });
});

const source = readFileSync(join(__dirname, "..", "useChat.ts"), "utf8");

describe("conversation delete wiring contract", () => {
  it("routes the remove mutation through the awaited settlement helper", () => {
    expect(source).toContain("refreshAfterConversationDelete");
    expect(source).toContain('removeQueries({ queryKey: ["conversation", id] })');
    expect(source).toContain('await qc.invalidateQueries({ queryKey: ["conversations"] })');
  });
});
