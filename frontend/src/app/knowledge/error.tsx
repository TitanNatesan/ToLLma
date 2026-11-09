"use client";

import { useEffect } from "react";
import { Button, PageContainer } from "@/components/ui";

export default function KnowledgeError({
  error,
  retry,
}: {
  error: Error & { digest?: string };
  retry: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <PageContainer testId="knowledge-error">
      <div className="flex flex-col items-center gap-3 py-16 text-center">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
          Something went wrong loading knowledge bases
        </h2>
        <Button size="sm" variant="outline" onClick={() => retry()} data-testid="knowledge-retry">
          Try again
        </Button>
      </div>
    </PageContainer>
  );
}
