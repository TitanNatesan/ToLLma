"use client";

import { Container } from "@/components/ui/layout";
import { DOCS_URL } from "@/lib/site";
import { useEffect, useRef } from "react";
import { useRevealOnScroll } from "@/lib/animations";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";
import { GuideCard } from "@/components/guides/GuideCard";
import {
  GUIDES,
  type GuideIllustrationId,
} from "@/components/guides/guide-data";
import { ProviderRoutingIllustration } from "@/components/guides/ProviderRoutingIllustration";
import { GuardrailIllustration } from "@/components/guides/GuardrailIllustration";
import { AuditTrailIllustration } from "@/components/guides/AuditTrailIllustration";
import { CodeShowcase } from "@/components/knowledge/CodeShowcase";

function GuideVisual({ illustration }: { illustration: GuideIllustrationId }) {
  if (illustration === "routing") return <ProviderRoutingIllustration />;
  if (illustration === "guardrail") return <GuardrailIllustration />;
  return <AuditTrailIllustration />;
}

// Dark knowledge band: three guide cards with interactive Hairline isometric
// headers on pastel bands, followed by the multi-language code showcase and
// docs link.
export default function Knowledge() {
  const revealRef = useRevealOnScroll({ staggerMs: 90 });
  const gridRef = useRef<HTMLDivElement | null>(null);

  /* Card stagger parallax: the three cards sit in a clean aligned row only
     while the grid is at the viewport center. When the grid is below
     center (entering), the outer cards offset vertically (±STAGGER) and
     glide back to alignment as the grid reaches center. Transform-only,
     rAF-throttled, inert under reduced motion (static aligned row). */
  useEffect(() => {
    const grid = gridRef.current;
    if (!grid || prefersReducedMotion()) return;
    const cards = Array.from(
      grid.querySelectorAll<HTMLElement>("[data-kcard]")
    );
    if (!cards.length) return;
    let raf = 0;
    const STAGGER = [-44, 0, 44];
    const update = () => {
      raf = 0;
      const rect = grid.getBoundingClientRect();
      const vh = window.innerHeight || 1;
      if (rect.bottom < -200 || rect.top > vh + 200) return;
      const center = rect.top + rect.height / 2;
      const p = Math.min(1, Math.max(0, (center - vh / 2) / (vh * 0.75)));
      for (let i = 0; i < cards.length; i++) {
        const off = (STAGGER[i % STAGGER.length] * p).toFixed(1);
        cards[i].style.transform =
          off === "0.0" ? "" : `translate3d(0, ${off}px, 0)`;
      }
    };
    const schedule = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule, { passive: true });
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      if (raf) cancelAnimationFrame(raf);
      for (const c of cards) c.style.transform = "";
    };
  }, []);

  return (
    <section id="knowledge" ref={revealRef} className="scroll-mt-16 bg-night text-cream">
      <Container width="wide" className="py-20 md:py-28">
        <p data-reveal className="text-xs font-medium text-cream/70">Guides</p>
        <h2 data-reveal className="mt-4 max-w-xl font-serif text-4xl font-medium tracking-tight md:text-5xl">
          A practical guide to the stack
        </h2>

        <div ref={gridRef} className="mx-auto mt-12 grid max-w-5xl gap-6 md:grid-cols-3">
          {GUIDES.map((guide, i) => (
            <div key={guide.id} data-kcard={i} className="h-full will-change-transform">
              <GuideCard
                guide={guide}
                illustration={<GuideVisual illustration={guide.illustration} />}
              />
            </div>
          ))}
        </div>

        <CodeShowcase />

        <div data-reveal className="mx-auto mt-10 flex max-w-5xl items-center gap-6">
          <span aria-hidden="true" className="h-px flex-1 bg-night-line" />
          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="guide-readmore inline-flex items-center gap-1.5 text-[0.95rem] font-semibold text-cream transition-opacity hover:opacity-70"
          >
            Read the docs <span aria-hidden="true">→</span>
          </a>
          <span aria-hidden="true" className="h-px flex-1 bg-night-line" />
        </div>
      </Container>

      <style>{`
        .gi-illus {
          position: relative;
          margin: 0;
          height: 224px;
          overflow: hidden;
          background-color: #f5e6a3;
        }
        .gi-illus__texture {
          position: absolute;
          inset: 0;
          pointer-events: none;
          background-image: radial-gradient(
            color-mix(in srgb, #171914 13%, transparent) 1px,
            transparent 1px
          );
          background-size: 16px 16px;
        }
        .gi-chip {
          position: absolute;
          left: 10px;
          top: 10px;
          z-index: 2;
          width: 34px;
          height: 34px;
          display: grid;
          place-items: center;
          border-radius: 8px;
          border: 1px solid rgba(23, 25, 20, 0.16);
          background: #fff;
          box-shadow: 0 1px 2px rgba(23, 25, 20, 0.14);
          pointer-events: none;
        }
        .gi-readout {
          position: absolute;
          right: 10px;
          top: 10px;
          z-index: 2;
          max-width: calc(100% - 62px);
          padding: 4px 9px;
          border-radius: 999px;
          border: 1px solid rgba(23, 25, 20, 0.18);
          background: rgba(255, 255, 250, 0.94);
          color: #171914;
          font-family: var(--font-mono), ui-monospace, monospace;
          font-size: 10px;
          font-weight: 500;
          line-height: 1.25;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          text-align: right;
          overflow-wrap: anywhere;
          pointer-events: none;
        }
        .gi-stage {
          position: absolute;
          inset: 0;
          z-index: 1;
        }
        .gi-stage .hl-scene {
          display: block;
          width: 100%;
          height: 100%;
        }
        .gi-scene .dash,
        .gi-scene .gi-guide {
          stroke-dasharray: 3 4;
        }
        .gi-hit {
          fill: transparent !important;
          stroke: none !important;
          pointer-events: all;
        }
        #knowledge .gi-title {
          min-height: 4rem;
        }
        #knowledge pre:focus-visible {
          outline-offset: -2px;
          border-bottom-left-radius: 1rem;
          border-bottom-right-radius: 1rem;
        }
        @media (min-width: 768px) and (max-width: 900px) {
          #knowledge .gi-title {
            min-height: 6rem;
          }
          #knowledge .gi-cat {
            font-size: 10px;
            letter-spacing: 0.08em;
            white-space: nowrap;
          }
        }
        .guide-card:hover,
        .guide-card:focus-within {
          border-color: color-mix(in srgb, var(--color-cream) 28%, var(--color-night-line));
        }
        @media (prefers-reduced-motion: no-preference) {
          #knowledge .guide-card:hover,
          #knowledge .guide-card:focus-within {
            transform: translateY(-4px) !important;
          }
        }
        @media (prefers-reduced-motion: reduce) {
          #knowledge,
          #knowledge *,
          #knowledge *::before,
          #knowledge *::after {
            animation: none !important;
            transition: none !important;
          }
        }
      `}</style>
    </section>
  );
}
