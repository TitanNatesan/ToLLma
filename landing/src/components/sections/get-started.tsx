"use client";

// Cream closing CTA, two columns: serif headline + copy left, black button
// on pixel-block decor right.
//
// Phase D motion (all transform/opacity, SSR-visible, reduced-motion static):
// magnetic + shine CTA button; the skyline tilts slightly toward the cursor
// (fine pointers only); blocks rise on entry with per-block parallax depths;
// a faint brand glow drifts behind the heading; a small square floats and
// rotates over the scroll range.
import { useEffect, useRef } from "react";
import { Container } from "@/components/ui/layout";
import { BlackButton } from "@/components/ui/primitives";
import { MagneticButton } from "@/components/ui/magnetic-button";
import { Reveal } from "@/components/ui/reveal";
import { useDataParallax } from "@/components/ui/parallax";
import { prefersReducedMotion, usePointerTilt } from "@/lib/animations";
import { DOCS_URL, GET_STARTED_URL } from "@/lib/site";

// Per-square parallax strengths across the collage — each square drifts at
// its own speed (and the small chip drifts against scroll) so the cluster
// has real depth as the section crosses the viewport. Driven by ONE
// section-measured loop (offsets stay in a sane ±px range and reverse
// exactly); spans carry data-depth, NOT data-parallax, so the shared scope
// driver never double-drives them. Transform-only, inert reduced-motion.
const BLOCKS: { cls: string; depth: number }[] = [
  { cls: "right-[8%] top-0 h-[38%] w-[34%]", depth: 1.1 },
  { cls: "right-[30%] top-[38%] h-[24%] w-[22%]", depth: 0.5 },
  { cls: "bottom-0 right-0 h-[38%] w-[62%]", depth: 0.8 },
  { cls: "bottom-[38%] left-[16%] h-[24%] w-[12%]", depth: -0.45 },
  { cls: "left-0 top-[30%] h-[20%] w-[10%]", depth: 0.2 },
];

function PixelBlocks() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root || prefersReducedMotion()) return;
    const squares = Array.from(root.querySelectorAll<HTMLElement>("[data-depth]"));
    if (!squares.length) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const section = root.closest("section");
      if (!section) return;
      const r = section.getBoundingClientRect();
      const vh = window.innerHeight || 1;
      const p = Math.min(1, Math.max(0, (vh - r.top) / (vh + r.height)));
      for (const s of squares) {
        const d = parseFloat(s.dataset.depth || "0");
        s.style.transform = `translate3d(0, ${((0.5 - p) * d * 100).toFixed(1)}px, 0)`;
      }
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (raf) cancelAnimationFrame(raf);
      for (const s of squares) s.style.transform = "";
    };
  }, []);
  return (
    <div ref={ref} aria-hidden="true" className="relative h-56 w-full overflow-hidden md:h-72">
      {BLOCKS.map((b, i) => (
        <span key={i} data-depth={b.depth} className={`absolute bg-coal ${b.cls}`} />
      ))}
    </div>
  );
}

// Small square that floats (0.4 parallax) and rotates (up to 6°) as the
// section crosses the viewport. translate + rotate only, rAF-throttled.
function FloatingSquare() {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || prefersReducedMotion()) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const section = el.closest("section");
      if (!section) return;
      const r = section.getBoundingClientRect();
      const vh = window.innerHeight || 1;
      const p = Math.min(1, Math.max(0, (vh - r.top) / (vh + r.height)));
      el.style.transform =
        `translate3d(0, ${((0.5 - p) * 0.4 * 100).toFixed(1)}px, 0) rotate(${(p * 6).toFixed(2)}deg)`;
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (raf) cancelAnimationFrame(raf);
      el.style.transform = "";
    };
  }, []);
  return (
    <span
      ref={ref}
      aria-hidden="true"
      className="absolute left-[4%] top-[10%] size-8 bg-coal/10"
    />
  );
}

export function CTA() {
  const parallaxRef = useDataParallax<HTMLDivElement>();
  const tiltRef = usePointerTilt<HTMLDivElement>(4);
  return (
    <section id="get-started" ref={parallaxRef} className="scroll-mt-20 overflow-hidden bg-cream">
      <Container width="wide" className="grid items-center gap-10 py-20 md:grid-cols-2 md:py-28">
        <div className="relative">
          <div aria-hidden="true" data-parallax="0.1" className="cta-glow absolute -inset-10" />
          <h2 className="relative max-w-md font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl">
            Run your own gateway.
          </h2>
          <p className="relative mt-5 max-w-md text-[1.05rem] leading-relaxed text-coal/70">
            One gateway for models and agents — with a workspace for keys, budgets, guardrails,
            knowledge, tools, and evals. Open source, Apache 2.0: your infra, your keys.
          </p>
          <p className="relative mt-4">
            <a
              href={DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-[44px] items-center py-1 text-[0.95rem] font-semibold text-coal"
            >
              <span className="foot-link inline-flex items-center gap-1.5">
                Read the docs <span aria-hidden="true">→</span>
              </span>
            </a>
          </p>
        </div>
        <div className="relative">
          <div ref={tiltRef}>
            <Reveal>
              <div className="relative">
                <PixelBlocks />
                <FloatingSquare />
              </div>
            </Reveal>
          </div>
          {/* Keep the CTA in flow below the collage (centered in the column):
              absolute right/bottom offsets clipped it off the left edge on
              narrow phones and collided with the black pixel block. */}
          <div className="mt-4 flex justify-center">
            <MagneticButton strength={6} shine>
              <BlackButton href={GET_STARTED_URL} ariaLabel="Get started with ToLLma" className="px-8 py-4">
                Get Started <span aria-hidden="true">→</span>
              </BlackButton>
            </MagneticButton>
          </div>
        </div>
      </Container>
    </section>
  );
}
