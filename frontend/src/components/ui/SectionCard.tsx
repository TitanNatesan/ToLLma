"use client";

import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { SectionHeader } from "./SectionHeader";

export interface SectionCardProps {
  id?: string;
  title: string;
  description?: string;
  action?: ReactNode;
  tone?: "title" | "label";
  children: ReactNode;
  className?: string;
  testId?: string;
}

/** Shared section shell: anchor target + canonical header + card body.
 *  Converges admin `SectionCard` (tone="label", no anchor) and analytics
 *  `SectionCard` (default tone + anchor id) — wrappers supply each site's
 *  tone. `scroll-mt-4` is always present; on admin cards without an id it is
 *  inert (no visual change). TrustSectionCard and docs DocSection stay
 *  separate (different contracts). */
export function SectionCard({
  id,
  title,
  description,
  action,
  tone = "title",
  children,
  className,
  testId,
}: SectionCardProps) {
  return (
    <section
      id={id}
      className={cn(
        "scroll-mt-4 rounded-xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-950",
        className,
      )}
      data-testid={testId}
    >
      <SectionHeader title={title} description={description} action={action} tone={tone} className="mb-4" />
      {children}
    </section>
  );
}
