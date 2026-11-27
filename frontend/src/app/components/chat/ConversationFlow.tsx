"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Bot, Crosshair, Minus, Plus, RotateCcw, User } from "lucide-react";
import { Button, Tooltip } from "@/components/ui/primitives";
import { useConversation } from "@/hooks/useChat";
import { shouldStallTwinFetch, useConversationPath, useConversationTree, useIntelligenceMutations } from "@/hooks/useConversationSearch";
import { useChatStore } from "@/store/chat";
import { toastApiError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import {
  layoutTree,
  linearTreeFallback,
  nodePreview,
  pathToLeaf,
  siblingIdsFor,
} from "./conversationFlowLayout";
import type { ConversationTreeNode } from "@/types";

export interface ConversationFlowGraphProps {
  nodes: ConversationTreeNode[];
  contentById: Map<string, string>;
  /** Leaf whose root→leaf chain renders highlighted (owner leaf on load,
   *  viewer selection afterwards on the public page). */
  selectedLeafId: string | null;
  onSelectNode?: (messageId: string) => void;
  disabled?: boolean;
  /** Scroll the selected leaf into view once per key (conversation/token). */
  revealKey?: string | null;
}

/**
 * Scroll a chat message to the top of the viewport. Reuses the existing
 * MessageView anchor (id={message.id}) — no extra data attribute needed.
 * Returns false when the element is not rendered yet so the caller can retry
 * after the conversation reload lands. Honors prefers-reduced-motion.
 */
export function scrollMessageToTop(messageId: string): boolean {
  if (typeof document === "undefined") return false;
  const element = document.getElementById(messageId);
  if (!element) return false;
  const reduce =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  element.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });
  return true;
}

/**
 * Hook-free flow graph: no queries, no mutations, no store. The private chat
 * wraps it with endpoint selection; the public share page drives it with
 * local-only state. Pure SVG edges + HTML buttons — no graph dependency.
 * Behavior-neutral: no chat scrolling here — the private wrapper owns that.
 */
export function ConversationFlowGraph({
  nodes,
  contentById,
  selectedLeafId,
  onSelectNode,
  disabled,
  revealKey,
}: ConversationFlowGraphProps) {
  const [zoom, setZoom] = useState(1);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const nodeRefs = useRef(new Map<string, HTMLButtonElement>());

  // Local parent-chain walk (spec sections 7-10): top-to-bottom message tree.
  // Roots on top, responses under requests, siblings side by side.
  const onPath = useMemo(() => new Set(pathToLeaf(nodes, selectedLeafId)), [nodes, selectedLeafId]);
  const activeLeafId = selectedLeafId;

  const layout = useMemo(() => layoutTree(nodes), [nodes]);
  const maxDepth = useMemo(
    () => (layout.positions.size > 0 ? Math.max(...[...layout.positions.values()].map((p) => p.depth)) : 0),
    [layout],
  );

  // Keep-active-in-view on conversation change (click-only afterwards, so
  // background refetches never yank the scroll position mid-exploration).
  const shownForRef = useRef<string | null>(null);
  useEffect(() => {
    if (!revealKey || shownForRef.current === revealKey || !activeLeafId) return;
    shownForRef.current = revealKey;
    const t = window.setTimeout(() => {
      nodeRefs.current.get(activeLeafId)?.scrollIntoView({ block: "nearest", inline: "nearest" });
    }, 150);
    return () => window.clearTimeout(t);
  }, [revealKey, activeLeafId]);

  if (nodes.length === 0) {
    return <p className="text-xs text-zinc-500 dark:text-zinc-400">No messages yet — send one to grow the tree.</p>;
  }

  const prefersReducedMotion = () =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const showActive = () => {
    if (activeLeafId)
      nodeRefs.current
        .get(activeLeafId)
        ?.scrollIntoView({
          block: "nearest",
          inline: "nearest",
          behavior: prefersReducedMotion() ? "auto" : "smooth",
        });
  };

  const handleSelect = (messageId: string) => {
    if (disabled || onPath.has(messageId)) return;
    onSelectNode?.(messageId);
  };

  return (
    <div className="flex flex-col gap-2" data-testid="conversation-flow-graph">
      <div className="flex items-center justify-between gap-2">
        <p className="truncate text-[10px] text-zinc-500 dark:text-zinc-400" data-testid="flow-meta">
          {nodes.length} node{nodes.length === 1 ? "" : "s"} · depth {maxDepth + 1}
          {layout.compact ? " · compact" : ""}
        </p>
        <div className="flex shrink-0 items-center gap-1" role="group" aria-label="Flow view controls">
          <Button
            size="sm"
            variant="ghost"
            className="h-6 w-6 p-0"
            onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.25).toFixed(2)))}
            disabled={zoom <= 0.5}
            aria-label="Zoom out"
            data-testid="flow-zoom-out"
          >
            <Minus className="size-3" />
          </Button>
          <span className="w-10 text-center font-mono text-[10px] text-zinc-500" aria-live="polite">
            {Math.round(zoom * 100)}%
          </span>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 w-6 p-0"
            onClick={() => setZoom((z) => Math.min(2, +(z + 0.25).toFixed(2)))}
            disabled={zoom >= 2}
            aria-label="Zoom in"
            data-testid="flow-zoom-in"
          >
            <Plus className="size-3" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 w-6 p-0"
            onClick={() => setZoom(1)}
            disabled={zoom === 1}
            aria-label="Reset zoom"
            data-testid="flow-zoom-reset"
          >
            <RotateCcw className="size-3" />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 w-6 p-0"
            onClick={showActive}
            disabled={!activeLeafId}
            aria-label="Show active response in flow"
            data-testid="flow-show-active"
          >
            <Crosshair className="size-3" />
          </Button>
        </div>
      </div>

      <div
        ref={scrollerRef}
        className="flex aspect-square overflow-auto rounded-md border border-zinc-100 bg-zinc-50/50 dark:border-zinc-800 dark:bg-zinc-900/40"
        data-testid="flow-scroller"
      >
        <div
          className="relative m-auto shrink-0"
          style={{
            width: Math.max(layout.width * zoom, 1),
            height: Math.max(layout.height * zoom, 1),
          }}
        >
          <svg
            width={layout.width * zoom}
            height={layout.height * zoom}
            className="absolute left-0 top-0"
            aria-hidden="true"
          >
            {layout.edges.map((e) => {
              const from = layout.positions.get(e.from);
              const to = layout.positions.get(e.to);
              if (!from || !to) return null;
              const x1 = (from.x + layout.nodeWidth / 2) * zoom;
              const y1 = (from.y + 44) * zoom;
              const x2 = (to.x + layout.nodeWidth / 2) * zoom;
              const y2 = to.y * zoom;
              const mid = (y1 + y2) / 2;
              const active = onPath.has(e.from) && onPath.has(e.to);
              return (
                <path
                  key={`${e.from}-${e.to}`}
                  d={`M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2}`}
                  fill="none"
                  strokeWidth={active ? 2 : 1.25}
                  className={active ? "stroke-tollma-500" : "stroke-zinc-300 dark:stroke-zinc-700"}
                />
              );
            })}
          </svg>
          {nodes.map((node) => {
            const pos = layout.positions.get(node.id);
            if (!pos) return null;
            const isActive = onPath.has(node.id);
            const isLeaf = node.id === activeLeafId;
            const isAssistant = node.role === "assistant";
            const status = (node.status ?? "").toLowerCase();
            const preview = nodePreview(node, contentById);
            const siblings = siblingIdsFor(nodes, node.id);
            const versionLabel = siblings.length > 1 ? `${siblings.indexOf(node.id) + 1}/${siblings.length}` : `v${node.version_number}`;
            const roleLabel = isAssistant ? "Response" : "Request";
            const versionText =
              siblings.length > 1
                ? `${siblings.indexOf(node.id) + 1} of ${siblings.length}`
                : `v${node.version_number}`;
            return (
              <Tooltip
                key={node.id}
                content={
                  <span className="block max-w-56 text-left">
                    <span className="block font-semibold">{`${roleLabel} ${versionText}`}</span>
                    <span className="block opacity-75">{status ? `Status: ${status}` : "Status: unknown"}</span>
                    <span className="block">{preview}</span>
                  </span>
                }
              >
                <button
                  ref={(el) => {
                    if (el) nodeRefs.current.set(node.id, el);
                    else nodeRefs.current.delete(node.id);
                  }}
                  type="button"
                  onClick={() => handleSelect(node.id)}
                  disabled={disabled}
                  aria-label={`Select ${roleLabel.toLowerCase()} ${versionLabel}${status ? `, ${status}` : ""}${isLeaf ? ", active" : ""}`}
                  aria-current={isLeaf ? "true" : undefined}
                  data-testid={`flow-node-${node.id}`}
                  data-active={isActive ? "true" : "false"}
                  className={cn(
                    "absolute flex items-center justify-center rounded-lg border transition-opacity",
                    isActive
                      ? "border-tollma-500 bg-white shadow-xs dark:bg-zinc-900"
                      : "border-zinc-200 bg-white/70 opacity-55 hover:opacity-90 dark:border-zinc-700 dark:bg-zinc-900/70",
                    isLeaf && "ring-2 ring-tollma-500",
                  )}
                  style={{
                    left: pos.x * zoom,
                    top: pos.y * zoom,
                    width: layout.nodeWidth * zoom,
                    height: 44 * zoom,
                  }}
                >
                  {isAssistant ? (
                    <Bot className="size-4 shrink-0 text-violet-500" aria-hidden="true" />
                  ) : (
                    <User className="size-4 shrink-0 text-zinc-500" aria-hidden="true" />
                  )}
                  <span
                    aria-hidden="true"
                    className={cn(
                      "absolute bottom-1 right-1 size-2 rounded-full",
                      status === "failed"
                        ? "bg-red-500"
                        : status === "cancelled"
                          ? "bg-amber-500"
                          : status === "running" || status === "queued"
                            ? "animate-pulse motion-reduce:animate-none bg-tollma-500"
                            : "bg-zinc-300 dark:bg-zinc-600",
                    )}
                  />
                </button>
              </Tooltip>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/**
 * Conversation Flow for the private chat (spec sections 7-10): feeds the
 * hook-free graph from the tree/path endpoints and routes node clicks
 * through the select endpoint. Clicking a node selects that branch and
 * reloads the conversation.
 */
export function ConversationFlow({ conversationId }: { conversationId: string | null }) {
  const streaming = useChatStore((s) => s.streaming);
  const optimisticMessages = useChatStore((s) => s.optimisticMessages);
  // Same stall as the message list: these queries share its cache keys, so an
  // unpaused fetch here would repopulate the twin the list just suppressed.
  const stallTwinFetch = shouldStallTwinFetch(streaming, optimisticMessages);
  const { data: treeData, isLoading: treeLoading } = useConversationTree(conversationId, { paused: stallTwinFetch });
  const { data: pathData } = useConversationPath(conversationId, { paused: stallTwinFetch });
  const { data: conversation } = useConversation(conversationId);
  const { select } = useIntelligenceMutations(conversationId);

  const persisted = useMemo(() => conversation?.messages ?? [], [conversation?.messages]);
  const contentById = useMemo(() => new Map(persisted.map((m) => [m.id, m.content])), [persisted]);

  // Tree endpoint mid-build (404) → linear fallback from persisted messages.
  // Never blank: with no conversation yet, show the empty hint instead.
  const nodes = useMemo(
    () => treeData?.nodes ?? (persisted.length > 0 ? linearTreeFallback(persisted) : []),
    [treeData, persisted],
  );
  const selectedLeafId = treeData?.active_leaf_id ?? pathData?.active_leaf_id ?? null;

  // The select endpoint resolves server-side first; the message may only
  // render once the invalidated conversation reload lands, so a missed
  // immediate scroll retries on the next persisted update.
  const pendingScrollRef = useRef<string | null>(null);
  useEffect(() => {
    const target = pendingScrollRef.current;
    if (!target || !persisted.some((m) => m.id === target)) return;
    if (scrollMessageToTop(target)) pendingScrollRef.current = null;
  }, [persisted]);

  const handleSelect = (messageId: string) => {
    if (!conversationId || streaming || select.isPending) return;
    pendingScrollRef.current = messageId;
    select.mutate(
      { conversationId, messageId },
      {
        onSuccess: () => scrollMessageToTop(messageId),
        onError: (error) => {
          pendingScrollRef.current = null;
          toastApiError(error, { title: "Could not switch branch" });
        },
      },
    );
  };

  if (!conversationId) {
    return <p className="text-xs text-zinc-500 dark:text-zinc-400">Open a conversation to see its flow.</p>;
  }
  if (treeLoading && nodes.length === 0) {
    return (
      <p className="text-xs text-zinc-500 dark:text-zinc-400" role="status">
        Loading flow…
      </p>
    );
  }

  return (
    <ConversationFlowGraph
      nodes={nodes}
      contentById={contentById}
      selectedLeafId={selectedLeafId}
      onSelectNode={handleSelect}
      disabled={streaming || select.isPending}
      revealKey={conversationId}
    />
  );
}
