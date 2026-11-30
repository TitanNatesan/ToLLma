"use client";

import type { ReactNode } from "react";
import { SectionCard as SharedSectionCard } from "@/components/ui/SectionCard";

export interface SectionCardProps {
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  testId?: string;
}

/** Admin section shell: shared card with the small uppercase label tone. */
export function SectionCard({ title, description, action, children, className, testId }: SectionCardProps) {
  return (
    <SharedSectionCard
      title={title}
      description={description}
      action={action}
      tone="label"
      className={className}
      testId={testId}
    >
      {children}
    </SharedSectionCard>
  );
}
