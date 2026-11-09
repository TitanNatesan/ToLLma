"use client";

import { useEffect } from "react";
import { Button, PageContainer } from "@/components/ui";

export default function MemoryError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <PageContainer testId="memory-error">
      <div className="flex flex-col items-center gap-3 py-16 text-center">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
          Something went wrong loading memory facts
        </h2>
        <Button size="sm" variant="outline" onClick={() => reset()} data-testid="memory-retry">
          Try again
        </Button>
      </div>
    </PageContainer>
  );
}
