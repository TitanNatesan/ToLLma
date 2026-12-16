"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { Eye, Lock } from "lucide-react";
import { ApiError, getPublicShare } from "@/services/api";
import type { PublicShare } from "@/types";
import { PublicConversationView } from "./components/PublicConversationView";

type ShareLoad =
  | { token: string; status: "ready"; data: PublicShare }
  | { token: string; status: "error"; notFound: boolean };

/** Public, read-only conversation view. No auth, no user or credential data. */
export default function PublicSharePage() {
  const params = useParams<{ token: string }>();
  const token = typeof params?.token === "string" ? params.token : "";
  const [loaded, setLoaded] = useState<ShareLoad | null>(null);

  // Load directly rather than through the shared query cache: session
  // bootstrap clears that cache when identity resolves, which can drop a
  // just-failed public-share query and strand the page in loading. This also
  // owns its abort so unmount/token changes never update state late.
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    let active = true;
    getPublicShare(token, controller.signal)
      .then((share) => {
        if (!active || controller.signal.aborted) return;
        setLoaded({ token, status: "ready", data: share });
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        if (err instanceof Error && err.name === "AbortError") return;
        setLoaded({
          token,
          status: "error",
          notFound: err instanceof ApiError && err.status === 404,
        });
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [token]);

  const current = token && loaded?.token === token ? loaded : null;
  const data = current?.status === "ready" ? current.data : null;
  const isError = !token || current?.status === "error";
  const notFound = !token || (current?.status === "error" && current.notFound);
  const isLoading = Boolean(token) && !current;

  return (
    <div className="min-h-screen bg-zinc-50 dark:bg-zinc-950">
      <header className="border-b border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 px-4 py-3">
          <span className="text-sm font-semibold tracking-tight">ToLLma</span>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-zinc-100 px-2.5 py-1 text-[10px] text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400">
            <Lock className="size-3" /> Read-only shared conversation
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-8" data-testid="public-share-page">
        {isLoading && <p className="text-sm text-zinc-400">Loading conversation…</p>}
        {isError && (
          <div className="mx-auto max-w-3xl rounded-xl border border-zinc-200 bg-white p-6 text-center dark:border-zinc-800 dark:bg-zinc-900">
            <p className="text-sm font-medium" data-testid="public-share-error">
              {notFound ? "This share link is no longer available." : "Could not load this shared conversation."}
            </p>
            <p className="mt-1 text-xs text-zinc-500">
              {notFound
                ? "It may have been disabled, regenerated, or expired."
                : "Check your connection and try again."}
            </p>
          </div>
        )}

        {data && (
          <>
            <div className="mx-auto max-w-3xl">
              <h1 className="text-2xl font-semibold tracking-tight" data-testid="public-share-title">
                {data.title}
              </h1>
              <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[11px] text-zinc-400">
                <span>{new Date(data.created_at).toLocaleString()}</span>
                {data.model_name && <span>· {data.model_name}</span>}
                {data.provider_name && <span>· {data.provider_name}</span>}
                <span className="inline-flex items-center gap-1">
                  <Eye className="size-3" /> {data.view_count}
                </span>
              </div>
            </div>

            <div className="mx-auto mt-6 max-w-3xl">
              <PublicConversationView data={data} token={token} />
            </div>
          </>
        )}
      </main>
    </div>
  );
}
