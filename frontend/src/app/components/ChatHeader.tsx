"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "@/lib/notify";
import { clearPendingConversation } from "@/lib/pendingConversation";
import {
  Download,
  FileJson,
  FileText,
  FlaskConical,
  GitBranch,
  Layers,
  MoreVertical,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  Plus,
  Share2,
  Sparkles,
  Trash2,
} from "lucide-react";
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Tooltip,
} from "@/components/ui";
import { BenchmarksDrawer } from "./chat/BenchmarksDrawer";
import { useConversation, useConversationMutations, useUsage } from "@/hooks/useChat";
import { useBranchTree } from "@/hooks/useConversationSearch";
import { ShareDialog } from "@/components/ui/ShareDialog";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { exportConversation, formatExportTruncationNotice } from "@/services/api";
import { toastApiError } from "@/lib/errors";
import { useModels, useProviders } from "@/hooks/useProviders";
import { useChatStore } from "@/store/chat";
import { cn } from "@/lib/utils";
import { fmtCost, fmtTokens } from "@/lib/utils";

export function ChatHeader() {
  const router = useRouter();
  const {
    activeConversationId,
    providerId,
    modelId,
    leftSidebarOpen,
    rightSidebarOpen,
    setConversation,
    setLeftSidebar,
    setRightSidebar,
  } = useChatStore();

  const { data: conv } = useConversation(activeConversationId);
  const { data: usage } = useUsage(activeConversationId);
  const { data: providers = [] } = useProviders();
  const { data: models = [] } = useModels();
  const mutations = useConversationMutations();

  const [renaming, setRenaming] = useState(false);
  const [titleInput, setTitleInput] = useState("");
  const [shareOpen, setShareOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [benchmarksOpen, setBenchmarksOpen] = useState(false);
  const streaming = useChatStore((s) => s.streaming);
  const { data: branchTree } = useBranchTree(activeConversationId);

  const activeProvider = providers.find((p) => p.id === providerId);
  const activeModel = models.find((m) => m.id === modelId);

  const title = conv?.title ?? "New conversation";

  function handleStartRename() {
    setTitleInput(title);
    setRenaming(true);
  }

  function handleSaveRename() {
    if (activeConversationId && titleInput.trim()) {
      mutations.rename.mutate({ id: activeConversationId, title: titleInput.trim() });
    }
    setRenaming(false);
  }

  async function handleExport(format: "md" | "json" | "pdf") {
    if (!activeConversationId) {
      toastApiError(new Error("No conversation to export"), {
        title: "No conversation to export",
      });
      return;
    }
    try {
      const result = await exportConversation(activeConversationId, format);
      toast.success(`Exported conversation as ${format.toUpperCase()}`);
      const notice = formatExportTruncationNotice(result);
      if (notice) {
        toast.warning(<span data-testid="export-truncated-notice">{notice}</span>);
      }
    } catch (error) {
      toastApiError(error, { title: "Export failed" });
    }
  }

  function handleDelete() {
    if (activeConversationId && !useChatStore.getState().streaming) {
      setDeleteOpen(true);
    }
  }

  async function confirmDelete() {
    if (!activeConversationId) return;
    await mutations.remove.mutateAsync(activeConversationId);
    setDeleteOpen(false);
    clearPendingConversation();
    setConversation(null);
    // The deleted id no longer resolves; `/` mints a fresh conversation.
    router.replace("/");
    toast.success("Conversation deleted");
  }

  const costFormatted = fmtCost(usage?.total_cost);

  return (
    <header className="flex h-12 w-full min-w-0 shrink-0 items-center justify-between gap-2 overflow-hidden border-b border-[var(--glass-border)] bg-[var(--glass-bg)] px-4 backdrop-blur-[var(--glass-blur)]">
      {/* Left: Title & Inline Rename */}
      <div className="flex items-center gap-2 min-w-0 flex-1">
        {!leftSidebarOpen && (
          <Tooltip content="Show sidebar">
            <Button
              size="sm"
              variant="ghost"
              // Mobile-only: desktop uses the shared shell reveal rail.
              className="h-8 w-8 p-0 -ml-1 text-zinc-500 shrink-0 md:hidden"
              onClick={() => setLeftSidebar(true)}
              aria-label="Open sidebar"
              data-testid="left-sidebar-toggle"
            >
              <PanelLeftOpen className="size-4" aria-hidden="true" />
            </Button>
          </Tooltip>
        )}
        {renaming ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSaveRename();
            }}
            className="flex items-center gap-1.5"
          >
            <input
              type="text"
              value={titleInput}
              onChange={(e) => setTitleInput(e.target.value)}
              onBlur={handleSaveRename}
              onKeyDown={(e) => e.key === "Escape" && setRenaming(false)}
              aria-label="Conversation title"
              className="h-7 rounded border border-zinc-300 bg-white px-2 text-xs font-semibold text-zinc-900 outline-none focus:border-zinc-500 focus-visible:ring-2 focus-visible:ring-[var(--glass-focus-ring,rgba(6,110,9,0.6))] dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </form>
        ) : (
          <button
            onClick={handleStartRename}
            className="group flex items-center gap-1.5 truncate text-left text-xs font-semibold text-zinc-900 transition-colors hover:text-zinc-600 dark:text-zinc-100 dark:hover:text-zinc-300"
            title="Click to rename conversation"
          >
            <span className="truncate max-w-[200px] sm:max-w-xs md:max-w-md">{title}</span>
            {(branchTree?.parent || (branchTree?.siblings?.length ?? 0) > 0) && (
              <span
                className="inline-flex shrink-0 items-center gap-1 rounded-full bg-tollma-50 px-2 py-0.5 text-[10px] text-tollma-700 dark:bg-tollma-950/40 dark:text-tollma-300"
                data-testid="branch-chip"
                title={branchTree?.current.branch_name ?? "Branch"}
              >
                <GitBranch className="size-3" aria-hidden="true" />
                {branchTree?.parent ? "branch" : `${branchTree?.children.length ?? 0} branches`}
              </span>
            )}
            <Pencil className="size-3 opacity-0 text-zinc-400 group-hover:opacity-100 transition-opacity" aria-hidden="true" />
          </button>
        )}

        {/* Mobile: single collapsed model · provider line */}
        {(activeModel || activeProvider) && (
          <span
            className="ml-1 min-w-0 flex-1 truncate text-[11px] text-zinc-400 sm:hidden"
            data-testid="header-model-provider-mobile"
            title={[activeModel?.name, activeProvider?.name].filter(Boolean).join(" · ")}
          >
            {[activeModel?.name, activeProvider?.name].filter(Boolean).join(" · ")}
          </span>
        )}

        {/* Model & Provider Badges in Header */}
        <div className="hidden sm:flex min-w-0 items-center gap-1.5 ml-2">
          {activeModel && (
            <Badge variant="secondary" className="gap-1 text-[10px] font-medium font-mono">
              <Sparkles className="size-2.5 text-zinc-400" aria-hidden="true" />
              <span>{activeModel.name}</span>
            </Badge>
          )}
          {activeProvider && (
            <Badge variant="outline" className="text-[10px] text-zinc-400 font-normal">
              {activeProvider.name}
            </Badge>
          )}
        </div>
      </div>

      {/* Right: Metrics & Actions */}
      <div className="flex items-center gap-2 shrink-0">
        {/* Telemetry Stats */}
        {usage && usage.total_tokens > 0 && (
          <div className="hidden md:flex items-center gap-3 text-xs text-zinc-500 font-mono pr-2 border-r border-zinc-200 dark:border-zinc-800">
            <span title="Total tokens used in this conversation">
              {fmtTokens(usage.total_tokens)} tok
            </span>
            <span title="Total estimated cost" className="text-tollma-600 dark:text-tollma-400 font-semibold">
              {costFormatted}
            </span>
          </div>
        )}

        {/* Action Controls */}
        <div className="flex items-center gap-1">
          <Tooltip content="Start new conversation">
            <Button
              size="sm"
              variant="ghost"
              className="h-8 w-8 p-0"
              onClick={() => {
                // Draft intent is synchronous; the router commit is async.
                clearPendingConversation();
                setConversation(null);
                router.push("/");
              }}
              aria-label="New chat"
            >
              <Plus className="size-3.5 text-zinc-500" aria-hidden="true" />
            </Button>
          </Tooltip>

          {/* Export & Manage Dropdown */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                data-testid="conversation-menu" size="sm" variant="ghost" className="h-8 w-8 p-0" aria-label="More actions">
                <MoreVertical className="size-3.5 text-zinc-500" aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-44 p-1 text-xs shadow-lg">
              <DropdownMenuItem onClick={() => void handleExport("pdf")} className="gap-2" data-testid="export-pdf">
                <FileText className="size-3.5" aria-hidden="true" />
                <span>Export as PDF</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setShareOpen(true)} className="gap-2" data-testid="header-share">
                <Share2 className="size-3.5" aria-hidden="true" />
                <span>Share conversation…</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleStartRename} className="gap-2">
                <Pencil className="size-3.5 text-zinc-400" aria-hidden="true" />
                <span>Rename Chat</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => void handleExport("md")} className="gap-2" data-testid="export-md">
                <FileText className="size-3.5 text-zinc-400" aria-hidden="true" />
                <span>Export as Markdown</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => void handleExport("json")} className="gap-2" data-testid="export-json">
                <FileJson className="size-3.5 text-zinc-400" aria-hidden="true" />
                <span>Export as JSON</span>
              </DropdownMenuItem>
              {activeConversationId && (
                <DropdownMenuItem
                  onClick={handleDelete}
                  disabled={streaming}
                  title={streaming ? "Stop generation before deleting" : undefined}
                  data-testid="delete-chat"
                  className="gap-2 text-red-600 dark:text-red-400 focus:text-red-600 dark:focus:text-red-400"
                >
                  <Trash2 className="size-3.5" aria-hidden="true" />
                  <span>Delete Chat</span>
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>

          <Tooltip content="View benchmarks">
            <Button
              size="sm"
              variant="ghost"
              className="h-8 w-8 p-0 ml-0.5 text-zinc-500"
              onClick={() => setBenchmarksOpen(true)}
              aria-label="View benchmarks"
              data-testid="benchmarks-open"
            >
              <FlaskConical className="size-4" aria-hidden="true" />
            </Button>
          </Tooltip>

          {/* Open Intelligence Panel (only shown when panel is closed) */}
          {!rightSidebarOpen && (
            <Tooltip content="Show Intelligence">
              <Button
                size="sm"
                variant="ghost"
                className="h-8 w-8 p-0 ml-0.5 text-zinc-500"
                onClick={() => setRightSidebar(true)}
                aria-label="Show intelligence panel"
                data-testid="right-sidebar-toggle"
              >
                <PanelRightOpen className="size-4" aria-hidden="true" />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>

      <ShareDialog conversationId={activeConversationId} onOpenChange={setShareOpen} open={shareOpen} />

      <BenchmarksDrawer open={benchmarksOpen} onClose={() => setBenchmarksOpen(false)} />

      <ConfirmDialog
        open={deleteOpen}
        destructive
        title={`Delete “${title}”?`}
        description="This permanently removes the conversation and all of its messages. This action cannot be undone."
        confirmLabel="Delete conversation"
        onConfirm={confirmDelete}
        onClose={() => setDeleteOpen(false)}
      />
    </header>
  );
}
