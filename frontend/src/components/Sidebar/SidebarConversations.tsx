"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { motion, AnimatePresence } from "framer-motion";
import { Pencil, Pin, Plus, Trash2 } from "lucide-react";
import { LoadingState } from "@/components/ui/LoadingState";
import { SearchInput } from "@/components/ui/SearchInput";
import { useConversationMutations, useConversationsInfinite } from "@/hooks/useChat";
import { useChatStore } from "@/store/chat";
import { useShallow } from "zustand/react/shallow";
import { toastApiError } from "@/lib/errors";
import { clearPendingConversation } from "@/lib/pendingConversation";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import type { Conversation } from "@/types";
import { cn } from "@/lib/utils";

/** Windowing for long conversation lists. Rows are uniform single-line
 *  items, so a fixed-pitch window with spacer divs preserves scroll height.
 *  Lists at or under the threshold render fully (today's behavior). */
const RECENT_WINDOW_THRESHOLD = 60;
const RECENT_OVERSCAN_ROWS = 10;
const RECENT_FALLBACK_ROW_H = 32;
const RECENT_ROW_GAP = 2; // matches space-y-0.5

function ConvItem({
  conv,
  active,
  deleteDisabled,
  onSelect,
  onRename,
  onPin,
  onDelete,
}: {
  conv: Conversation;
  active: boolean;
  deleteDisabled?: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
  onPin: () => void;
  onDelete: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState(conv.title);

  if (renaming) {
    return (
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onRename(title);
          setRenaming(false);
        }}
        className="px-2 py-0.5"
      >
        <input
          autoFocus
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => {
            if (title.trim() && title.trim() !== conv.title) onRename(title.trim());
            setRenaming(false);
          }}
          onKeyDown={(e) => e.key === "Escape" && setRenaming(false)}
          aria-label="Conversation title"
          className="h-7 w-full rounded border border-zinc-300 bg-white px-2 text-xs outline-none focus:border-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 dark:border-zinc-700 dark:bg-zinc-900"
        />
      </form>
    );
  }

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: -8 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: -8 }}
      transition={{ duration: 0.15 }}
      className={cn(
        "group flex items-center gap-1 rounded-md px-2 py-1 text-xs transition-colors hover:bg-zinc-100 dark:hover:bg-zinc-800",
        active && "bg-zinc-900 font-medium text-white dark:bg-zinc-100 dark:text-zinc-900",
      )}
    >
      {conv.is_pinned && (
        <span title="Pinned">
          <Pin className="size-3 shrink-0 text-amber-500 fill-amber-500" />
        </span>
      )}
      <button
        className="flex-1 truncate rounded text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60"
        onClick={onSelect}
        title={conv.title}
        data-testid={`conversation-item-${conv.id}`}
      >
        {conv.title}
      </button>
      <span className="invisible flex shrink-0 items-center gap-0.5 group-hover:visible group-focus-within:visible">
        <button
          onClick={onPin}
          className="rounded p-1.5 text-zinc-400 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 dark:hover:bg-zinc-700"
          title={conv.is_pinned ? "Unpin" : "Pin"}
          aria-label={conv.is_pinned ? "Unpin" : "Pin"}
          data-testid={`pin-button-${conv.id}`}
        >
          <Pin
            className={cn("size-3", conv.is_pinned ? "text-amber-500 fill-amber-500" : "text-zinc-400")}
          />
        </button>
        <button
          onClick={() => {
            setTitle(conv.title);
            setRenaming(true);
          }}
          className="rounded p-1.5 text-zinc-400 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 dark:hover:bg-zinc-700"
          title="Rename"
          aria-label="Rename"
          data-testid={`rename-button-${conv.id}`}
        >
          <Pencil className="size-3" />
        </button>
        <button
          onClick={onDelete}
          disabled={deleteDisabled}
          className="rounded p-1.5 text-red-500 hover:bg-red-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-red-900/30"
          title={deleteDisabled ? "Stop generation before deleting" : "Delete"}
          aria-label={deleteDisabled ? "Stop generation before deleting" : "Delete"}
          data-testid={`delete-button-${conv.id}`}
        >
          <Trash2 className="size-3" />
        </button>
      </span>
    </motion.div>
  );
}

/** Chat context: new chat, conversation search, pinned + recent lists. */
export function SidebarConversations() {
  const router = useRouter();
  const { activeConversationId, sidebarSearch, setConversation, setSearch } = useChatStore(
    useShallow((s) => ({
      activeConversationId: s.activeConversationId,
      sidebarSearch: s.sidebarSearch,
      setConversation: s.setConversation,
      setSearch: s.setSearch,
    })),
  );
  const streaming = useChatStore((s) => s.streaming);
  const feed = useConversationsInfinite(sidebarSearch);
  const mutations = useConversationMutations();
  const searchRef = useRef<HTMLInputElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const [deleteTarget, setDeleteTarget] = useState<Conversation | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const recentWrapRef = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState({ top: 0, height: 640 });
  const [rowH, setRowH] = useState(RECENT_FALLBACK_ROW_H);

  // Flatten pages, dedupe by id (search refetch races can overlap).
  const convs = (() => {
    const seen = new Set<string>();
    const out: Conversation[] = [];
    for (const page of feed.data?.pages ?? []) {
      for (const c of page.items) {
        if (seen.has(c.id)) continue;
        seen.add(c.id);
        out.push(c);
      }
    }
    return out;
  })();

  // Near-bottom sentinel loads the next cursor page. Scroll position is
  // preserved (append-only, stable keys); observer disconnects on unmount.
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !feed.hasNextPage) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && !feed.isFetchingNextPage) {
          void feed.fetchNextPage();
        }
      },
      { rootMargin: "240px" },
    );
    io.observe(el);
    return () => io.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.hasNextPage, feed.isFetchingNextPage, feed.data]);

  // Calibrate the uniform row height from the first rendered recent row.
  const measureRowRef = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const h = el.offsetHeight;
    if (h > 0) {
      setRowH((prev) => (Math.abs(prev - h) > 1 ? h : prev));
    }
  }, []);

  // Track the scroll position of the conversation list (rAF-throttled,
  // passive) so the recent-section window follows the viewport. The offset
  // is measured wrap-relative, so the pinned section above needs no math.
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    let raf = 0;
    const update = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const wrap = recentWrapRef.current;
        const rel = wrap
          ? wrap.getBoundingClientRect().top - el.getBoundingClientRect().top
          : 0;
        setViewport({ top: Math.max(0, -rel), height: el.clientHeight });
      });
    };
    update();
    el.addEventListener("scroll", update, { passive: true });
    return () => {
      cancelAnimationFrame(raf);
      el.removeEventListener("scroll", update);
    };
  }, []);

  // New chat is a draft: no database row until the first message is sent.
  // The store is cleared synchronously so a send fired immediately after the
  // click already sees the draft route (the URL/router commit is async).
  const newChat = useCallback(() => {
    // Explicit draft intent: drop the recovery marker so a just-sent draft
    // cannot drag this fresh chat back to its conversation.
    clearPendingConversation();
    setConversation(null);
    router.push("/");
  }, [router, setConversation]);

  const select = useCallback(
    (id: string) => {
      setConversation(id);
      router.push(`/c/${id}`);
    },
    [router, setConversation],
  );

  // Deleting mid-stream would race the live generation: the confirm path
  // re-checks, and the buttons are disabled while streaming.
  async function confirmDelete() {
    if (!deleteTarget || useChatStore.getState().streaming) return;
    const id = deleteTarget.id;
    await mutations.remove.mutateAsync(id);
    setDeleteTarget(null);
    if (activeConversationId === id) {
      setConversation(null);
      router.replace("/");
    }
  }

  // Ctrl+Shift+F / "Search Conversations" command.
  useEffect(() => {
    function focusSearch() {
      searchRef.current?.focus();
      searchRef.current?.select();
    }
    window.addEventListener("tollma:focus-conversation-search", focusSearch);
    return () => window.removeEventListener("tollma:focus-conversation-search", focusSearch);
  }, []);

  // Draft chats never reach the database, and abandoned empty chats stay hidden.
  const visibleConvs = convs.filter((c) => (c.message_count ?? 0) > 0);
  const pinnedConvs = visibleConvs.filter((c) => c.is_pinned);
  const recentConvs = visibleConvs.filter((c) => !c.is_pinned);

  // Window the recent section only when it is long; the pinned section is
  // small and always renders fully. Spacers stand in for unmounted rows so
  // scroll height, the sentinel, and keyboard/focus order are preserved.
  const recentWindowed = recentConvs.length > RECENT_WINDOW_THRESHOLD;
  const recentPitch = rowH + RECENT_ROW_GAP;
  const winStart = recentWindowed
    ? Math.max(0, Math.floor(viewport.top / recentPitch) - RECENT_OVERSCAN_ROWS)
    : 0;
  const winEnd = recentWindowed
    ? Math.min(
        recentConvs.length,
        Math.ceil((viewport.top + viewport.height) / recentPitch) + RECENT_OVERSCAN_ROWS,
      )
    : recentConvs.length;

  const renderRecentConv = (c: Conversation) => (
    <ConvItem
      key={c.id}
      conv={c}
      active={activeConversationId === c.id}
      deleteDisabled={streaming}
      onSelect={() => select(c.id)}
      onRename={(t) => mutations.rename.mutate({ id: c.id, title: t })}
      onPin={() =>
        mutations.pin.mutate({ id: c.id, pinned: !c.is_pinned })
      }
      onDelete={() => setDeleteTarget(c)}
    />
  );

  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden" aria-label="Conversations">
      {/* New Chat Button */}
      <div className="p-2.5 pb-2">
        <button
          onClick={newChat}
          data-testid="new-chat"
          className="flex w-full items-center justify-center gap-2 rounded-[var(--radius-sm,8px)] border border-zinc-300 bg-white px-3 py-2 text-xs font-semibold text-zinc-900 shadow-sm transition-colors hover:bg-zinc-50 hover:border-zinc-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
        >
          <Plus className="size-3.5" />
          <span>New chat</span>
        </button>
      </div>

      {/* Conversation Search Input */}
      <div className="px-2 pb-2">
        <SearchInput
          ref={searchRef}
          placeholder="Search conversations…"
          value={sidebarSearch}
          onChange={(e) => setSearch(e.target.value)}
          onClear={() => setSearch("")}
          aria-label="Search conversations"
          data-testid="conversation-search"
        />
      </div>

      {/* Conversation List */}
      <div ref={listRef} className="flex-1 overflow-y-auto px-2 py-2 pt-0 space-y-0.5">
        {/* Pinned section */}
        <AnimatePresence>
          {pinnedConvs.length > 0 && (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
            >
              <p className="mb-1 px-2 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                Pinned
              </p>
              <div className="space-y-0.5">
                {pinnedConvs.map((c) => (
                  <ConvItem
                    key={c.id}
                    conv={c}
                    active={activeConversationId === c.id}
                    deleteDisabled={streaming}
                    onSelect={() => select(c.id)}
                    onRename={(t) => mutations.rename.mutate({ id: c.id, title: t })}
                    onPin={() =>
                      mutations.pin.mutate({ id: c.id, pinned: !c.is_pinned })
                    }
                    onDelete={() => setDeleteTarget(c)}
                  />
                ))}
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Recent section */}
        {recentConvs.length > 0 && (
          <div>
            {pinnedConvs.length > 0 && (
              <p className="mb-1 mt-2 px-2 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                Recent
              </p>
            )}
            <div className="space-y-0.5" ref={recentWrapRef}>
              <AnimatePresence>
                {recentWindowed && winStart > 0 && (
                  <div key="recent-win-top" aria-hidden style={{ height: winStart * recentPitch }} />
                )}
                {recentWindowed
                  ? recentConvs
                      .slice(winStart, winEnd)
                      .map((c, i) => (
                        <div key={c.id} ref={i === 0 ? measureRowRef : undefined}>
                          {renderRecentConv(c)}
                        </div>
                      ))
                  : recentConvs.map((c) => renderRecentConv(c))}
                {recentWindowed && winEnd < recentConvs.length && (
                  <div
                    key="recent-win-bottom"
                    aria-hidden
                    style={{ height: (recentConvs.length - winEnd) * recentPitch }}
                  />
                )}
              </AnimatePresence>
            </div>
          </div>
        )}

        {feed.isPending && (
          <div className="px-2 py-6" data-testid="conversations-loading">
            <LoadingState message="Loading conversations…" />
          </div>
        )}
        {feed.isError && convs.length === 0 && (
          <div className="flex flex-col items-center gap-2 px-2 py-6 text-center">
            <p className="text-xs text-zinc-400">Couldn&apos;t load conversations.</p>
            <button
              type="button"
              onClick={() => void feed.refetch()}
              data-testid="conversations-retry"
              className="rounded-md border border-zinc-300 px-2.5 py-1 text-xs font-medium text-zinc-600 hover:bg-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              Retry
            </button>
          </div>
        )}
        {!feed.isPending && !feed.isError && convs.length === 0 && (
          <p className="px-2 py-6 text-center text-xs text-zinc-400">
            {sidebarSearch ? "No conversations found" : "No conversations yet"}
          </p>
        )}
        {/* Infinite-scroll sentinel: compact loader, then end-of-list. */}
        <div ref={sentinelRef} aria-hidden className="h-px" />
        {feed.isFetchingNextPage && (
          <p className="px-2 py-2 text-center text-[11px] text-zinc-400" data-testid="conversations-loading-more">
            Loading more…
          </p>
        )}
        {!feed.isPending && !feed.hasNextPage && convs.length > 0 && (
          <p className="px-2 py-2 text-center text-[11px] text-zinc-400" data-testid="conversations-end">
            {feed.isError ? (
              <button type="button" onClick={() => void feed.fetchNextPage()} className="rounded underline hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60">
                Retry loading more
              </button>
            ) : (
              "No more conversations"
            )}
          </p>
        )}
      </div>

      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.title ?? ""}”?`}
        description="This permanently removes the conversation and all of its messages. This action cannot be undone."
        confirmLabel="Delete conversation"
        onConfirm={confirmDelete}
        onClose={() => setDeleteTarget(null)}
      />
    </section>
  );
}
