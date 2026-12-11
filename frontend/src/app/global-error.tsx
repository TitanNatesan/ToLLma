"use client";

import { useEffect } from "react";

/**
 * Last-resort boundary: replaces the root layout when it fails, so it renders
 * its own document and cannot rely on app styles or components. Keep it
 * dependency-free and inline-styled.
 */
export default function GlobalError({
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
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "#ffffff",
          color: "#18181b",
          fontFamily: "system-ui, -apple-system, sans-serif",
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 12,
            padding: 24,
            textAlign: "center",
          }}
        >
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>
            Something went wrong
          </h2>
          <button
            type="button"
            onClick={() => retry()}
            data-testid="global-retry"
            style={{
              borderRadius: 8,
              border: "1px solid #d4d4d8",
              background: "transparent",
              color: "#3f3f46",
              padding: "6px 12px",
              fontSize: 13,
              cursor: "pointer",
            }}
          >
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
