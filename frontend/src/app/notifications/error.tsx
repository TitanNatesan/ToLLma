"use client";

import { useEffect } from "react";
import { Button, PageContainer } from "@/components/ui";

export default function NotificationsError({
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
    <PageContainer testId="notifications-error">
      <div className="flex flex-col items-center gap-3 py-16 text-center">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
          Something went wrong loading notifications
        </h2>
        <Button size="sm" variant="outline" onClick={() => retry()} data-testid="notifications-retry">
          Try again
        </Button>
      </div>
    </PageContainer>
  );
}
