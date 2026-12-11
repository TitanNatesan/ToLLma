"use client";

import { useEffect } from "react";
import { Button, PageContainer } from "@/components/ui";

export default function SignupError({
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
    <PageContainer testId="signup-error">
      <div className="flex flex-col items-center gap-3 py-16 text-center">
        <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
          Something went wrong loading the sign-up page
        </h2>
        <Button size="sm" variant="outline" onClick={() => retry()} data-testid="signup-retry">
          Try again
        </Button>
      </div>
    </PageContainer>
  );
}
