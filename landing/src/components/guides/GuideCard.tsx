import type { ReactNode } from "react";
import type { GuideMeta } from "./guide-data";

export interface GuideCardProps {
  guide: GuideMeta;
  /** Header illustration node (guide-specific Hairline scene wrapper). */
  illustration: ReactNode;
  /** Adds data-reveal for the section's scroll reveal. Default true. */
  reveal?: boolean;
}

/**
 * Dark editorial guide card: illustration header + category line, serif
 * title, summary, and the single focusable Read more link. Hover lift and
 * underline sweep come from the shared .guide-card/.guide-readmore rules.
 */
export function GuideCard({
  guide,
  illustration,
  reveal = true,
}: GuideCardProps) {
  return (
    <article
      id={guide.id}
      data-reveal={reveal ? "" : undefined}
      data-guide-card={guide.id}
      className="guide-card flex h-full flex-col border border-night-line bg-night"
    >
      {illustration}
      <div className="flex flex-1 flex-col gap-2.5 p-6">
        <p className="gi-cat text-xs font-semibold uppercase tracking-[0.14em] text-cream/70">
          Guide <span aria-hidden="true">•</span> {guide.topic}
        </p>
        <h3 className="gi-title font-serif text-[1.45rem] font-medium leading-snug">
          {guide.title}
        </h3>
        <p className="gi-summary flex-1 text-[0.95rem] leading-relaxed text-cream/70">
          {guide.summary}
        </p>
        <a
          href={guide.href}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`${guide.linkLabel}: ${guide.title}`}
          className="guide-readmore mt-auto inline-flex w-fit items-center gap-1.5 pt-3 text-[0.95rem] font-semibold text-cream"
        >
          {guide.linkLabel} <span aria-hidden="true">→</span>
        </a>
      </div>
    </article>
  );
}
