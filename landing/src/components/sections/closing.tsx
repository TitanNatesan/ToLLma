"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Container } from "@/components/ui/layout";
import { IconChat, IconGitHub } from "@/components/ui/icons";
import StickerPeel from "@/components/ui/sticker-peel";
import GradientASCII from "@/components/ui/gradient-ascii";
import { useReducedMotion, useRevealOnScroll } from "@/lib/animations";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";
import {
  DOCS_URL,
  GET_STARTED_URL,
  GITHUB_URL,
  ISSUES_URL,
  LEGAL_URL,
  LICENSE_URL,
  PRIVACY_URL,
  ROADMAP_URL,
  SECURITY_URL,
  TERMS_URL,
} from "@/lib/site";
import tollmaLight from "./brand/tollma-light-256.png";

const MODELS_DEV_URL = "https://models.dev";

// Cream footer: brand mark + Stay-connected strip, 6 semantic nav columns
// (all hrefs are verified canonical site.ts links or in-page anchors),
// giant self-hosted Jersey 10 wordmark (per-letter scroll parallax), and
// the copyright + GitHub/Issues icon bar at the bottom.
//
// Motion: link underlines sweep left → right; wordmark letters shear
// on scroll (per-letter speeds, rAF, inert under reduced-motion);
// columns fade up in sequence; headings share one baseline (min-h-8).
// WebGL marks (StickerPeel + GradientASCII) mount only after hydration
// when WebGL2 is available AND reduced-motion is not requested; reduced,
// no-GL, and pre-ready renders use the static brand PNG + CSS footer glow.
const COLS: { title: string; links: { label: string; href: string; external?: boolean }[] }[] = [
  {
    title: "Platform",
    links: [
      { label: "Overview", href: "#top" },
      { label: "What we do", href: "#what-we-do" },
      { label: "Workspace", href: "#workspace" },
      { label: "How it works", href: "#platform" },
      { label: "Outcomes", href: "#outcomes" },
    ],
  },
  {
    title: "Providers",
    links: [
      { label: "Provider overview", href: "#providers" },
      { label: "Models.dev", href: MODELS_DEV_URL, external: true },
      { label: "API docs", href: DOCS_URL, external: true },
    ],
  },
  {
    title: "Guides",
    links: [
      { label: "Routing & APIs", href: "#guide-routing" },
      { label: "Governance", href: "#guide-governance" },
      { label: "Observability", href: "#guide-observability" },
    ],
  },
  {
    title: "Open source",
    links: [
      { label: "GitHub", href: GITHUB_URL, external: true },
      { label: "Issues", href: ISSUES_URL, external: true },
      { label: "License", href: LICENSE_URL, external: true },
      { label: "Roadmap", href: ROADMAP_URL, external: true },
    ],
  },
  {
    title: "Get started",
    links: [
      { label: "Quick start", href: GET_STARTED_URL, external: true },
      { label: "Documentation", href: DOCS_URL, external: true },
      { label: "Security", href: SECURITY_URL, external: true },
    ],
  },
  {
    title: "Legal",
    links: [
      { label: "Privacy notice", href: PRIVACY_URL, external: true },
      { label: "Terms of service", href: TERMS_URL, external: true },
      { label: "Legal index", href: LEGAL_URL, external: true },
    ],
  },
];

// Per-letter scroll parallax: T rides fastest, a
// slowest, so the word shears gently while the footer scrolls through —
// fully reversible. Uses the independent `translate` property on static
// spans, so nothing fights over styles. Measured off .foot-pressure
// (never self-measured). Static when reduced-motion is preferred.
// Scaled with the page-wide parallax gain so the wordmark shears harder.
const LETTER_SPEEDS = [-5.1, -2.55, -3.4, -0.17, -1.7, -0.34];
function useWordmarkParallax() {
  useEffect(() => {
    const word = document.querySelector<HTMLElement>("#company .foot-wordmark");
    if (!word || prefersReducedMotion()) return;
    const spans = Array.from(word.querySelectorAll<HTMLElement>("span"));
    if (!spans.length) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const block = word.parentElement;
      if (!block) return;
      const rect = block.getBoundingClientRect();
      const vh = window.innerHeight || 1;
      const progress = (vh - rect.top) / (vh + rect.height) - 0.5;
      // Anchor to the end state (footer can't scroll past page bottom,
      // so the word would otherwise rest sheared). Zero at max scroll,
      // alive mid-passage, still a pure function of scroll position.
      const docH = document.documentElement.scrollHeight;
      const maxScroll = Math.max(1, docH - vh);
      const rectTopAtEnd = rect.top + window.scrollY - maxScroll;
      const endP = (vh - rectTopAtEnd) / (vh + rect.height) - 0.5;
      const p = progress - endP;
      spans.forEach((s, i) => {
        const sp = LETTER_SPEEDS[i % LETTER_SPEEDS.length];
        s.style.translate = `0 ${(p * sp * 100).toFixed(2)}px`;
      });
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
      for (const s of spans) s.style.translate = "";
    };
  }, []);
}

export function Footer() {
  const revealRef = useRevealOnScroll({ staggerMs: 90, y: 16 });
  useWordmarkParallax();
  // Reactive reduced-motion preference + mounted/WebGL2 capability check.
  // SSR and the first client render show the static PNG (no canvas), so
  // hydration matches; WebGL marks mount only once motion is allowed and
  // WebGL2 is available. Reduced-motion never mounts a canvas at all.
  const reduced = useReducedMotion();
  const [mounted, setMounted] = useState(false);
  const [noGL, setNoGL] = useState(false);
  useEffect(() => {
    setMounted(true);
    try {
      if (!document.createElement("canvas").getContext("webgl2")) setNoGL(true);
    } catch {
      setNoGL(true);
    }
  }, []);
  const glReady = mounted && !reduced && !noGL;
  return (
    <footer id="company" ref={revealRef} className="relative scroll-mt-20 overflow-clip rounded-t-[40px] bg-cream pb-4 md:rounded-t-[64px] md:pb-5">
      {/* Ambient ASCII wash behind the whole footer: cream/sand glyph
          field drifting behind the footer content (lightMode on).
          Decorative only (aria-hidden, pointer-transparent); only mounts
          when WebGL2 + motion are both available. */}
      {glReady && (
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 opacity-[0.40]">
          <GradientASCII
            colors={["#d8d0b8", "#e6e0cd", "#bfb59c", "#9d937a"]}
            shape="rise"
            characters=" =+xX0S8#@"
            cellSize={20}
            density={0.65}
            glyphOpacity={0.8}
            gradientOpacity={0.6}
            scale={3.6}
            glow={0.1}
            flicker={0.1}
            speed={0.6}
            flow={0.4}
            grain={0.05}
            mouseInteraction={true}
            clickEffect="wave"
            intro={true}
            lightMode={true}
          />
        </div>
      )}
      <Container width="wide" className="relative pt-10 md:pt-12">
        <div className="grid gap-10 lg:grid-cols-[minmax(0,2fr)_minmax(0,10fr)]">
          <div data-reveal className="flex flex-col items-start gap-3">
            {/* Brand block: decorative peelable logo mark spans the full
                column width (the wordmark link below names the home link).
                Reduced-motion / no-GL / pre-ready render the static PNG
                inside the same aria-hidden frame. */}
            <div className="w-full max-w-56 lg:max-w-none">
            <div aria-hidden="true" className="relative aspect-square w-full">
              {glReady ? (
                <StickerPeel
                  imageSrc={tollmaLight.src}
                  width={200}
                  finish="gloss"
                  draggable={false}
                  backColor="#ddd8cc"
                  peelBackHoverPct={25}
                  peelBackActivePct={40}
                />
              ) : (
                <img
                  src={tollmaLight.src}
                  alt=""
                  width={256}
                  height={256}
                  className="h-auto w-full"
                />
              )}
            </div>
            <Link href="#top" aria-label="ToLLma home" className="block w-full">
              <span
                className="block w-full text-justify text-3xl tracking-tight text-coal [text-align-last:justify] [text-justify:inter-character]"
                style={{ fontFamily: 'var(--font-jersey), "Jersey 10", sans-serif', fontWeight: 400 }}
              >
                ToLLma
              </span>
            </Link>
            </div>
          </div>
          <nav className="grid grid-cols-2 gap-x-8 gap-y-10 min-[560px]:grid-cols-3 xl:grid-cols-6 xl:gap-x-10" aria-label="Footer">
            {COLS.map((c) => (
              <div key={c.title} data-reveal className="flex min-w-0 flex-col items-start gap-5">
                <h3 className="flex min-h-5 items-start text-[11px] font-semibold uppercase tracking-[0.12em] text-coal/60">{c.title}</h3>
                <ul className="flex flex-col items-start gap-3">
                  {c.links.map((l) =>
                    l.external ? (
                      <li key={l.label} className="min-w-0">
                        <a
                          href={l.href}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="foot-link inline-flex min-h-6 items-center py-1 -my-1 text-sm leading-snug text-coal/75"
                        >
                          {l.label}
                        </a>
                      </li>
                    ) : (
                      <li key={l.label} className="min-w-0">
                        <Link
                          href={l.href}
                          className="foot-link inline-flex min-h-6 items-center py-1 -my-1 text-sm leading-snug text-coal/75"
                        >
                          {l.label}
                        </Link>
                      </li>
                    )
                  )}
                </ul>
              </div>
            ))}
          </nav>
        </div>
        {/* Meta strip: project line + license on the left, connection links
            grouped on the right. A top rule separates it from the column
            grid so the footer reads as three clear bands (brand/nav,
            meta, wordmark, legal). */}
        <div data-reveal className="mt-12 border-t border-cream-line pt-6">
          <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
            <div className="max-w-md">
              <p className="font-serif text-lg leading-snug text-coal">
                The open source AI gateway for models and agents.
              </p>
              <p className="mt-1.5 text-sm leading-relaxed text-coal/60">
                Self-hosted with Docker Compose · Apache 2.0
              </p>
              <span className="foot-pill mt-3 inline-flex">Apache 2.0 · Self-hosted</span>
            </div>
            <div className="flex flex-col gap-2.5">
              <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-coal/50">
                Stay connected
              </span>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
                <a
                  href={GITHUB_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="ToLLma GitHub repository"
                  className="foot-link inline-flex min-h-6 items-center gap-1.5 py-1 text-sm leading-snug text-coal/75"
                >
                  <IconGitHub size={15} /> GitHub repository
                </a>
                <a
                  href={ISSUES_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="ToLLma GitHub issues"
                  className="foot-link inline-flex min-h-6 items-center gap-1.5 py-1 text-sm leading-snug text-coal/75"
                >
                  <IconChat size={15} /> GitHub Issues
                </a>
                <a
                  href={ROADMAP_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="foot-link inline-flex min-h-6 items-center py-1 text-sm leading-snug text-coal/75"
                >
                  Roadmap
                </a>
              </div>
            </div>
          </div>
        </div>
        {/* Giant wordmark: plain Jersey 10 pixel face (no engine).
            Static per-letter spans ride the scroll parallax below;
            flex spreads the line edge to edge, clamp() sizes it, so it
            can never overflow by construction. Decorative duplicate of
            the logo wordmark (aria-hidden, the nav link names it). */}
      </Container>
      <div data-reveal className="foot-pressure relative">
        <div aria-hidden="true" className="foot-wordmark">
          {"tOllMA".split("").map((ch, i) => (
            <span key={i} data-letter="" className="foot-letter">
              {ch}
            </span>
          ))}
        </div>
      </div>
      <Container width="wide" className="relative pb-0.5 pt-8">
        <div data-reveal className="flex flex-col gap-2 border-t border-cream-line pt-2 text-sm text-coal/70 sm:flex-row sm:items-center sm:justify-between">
          <p>© <span suppressHydrationWarning>{new Date().getFullYear()}</span> ToLLma · Apache-2.0</p>
          {/* Real destinations only: GitHub + Issues icons (Privacy/Terms
              live in the Legal column above). */}
          <p className="flex items-center gap-5">
            <span className="flex items-center gap-3">
              <a
                href={GITHUB_URL}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="ToLLma on GitHub"
                className="inline-flex size-8 items-center justify-center -m-1 text-coal/70 transition-colors duration-200 hover:text-coal"
              >
                <IconGitHub size={18} />
              </a>
              <a
                href={ISSUES_URL}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="ToLLma GitHub issues"
                className="inline-flex size-8 items-center justify-center -m-1 text-coal/70 transition-colors duration-200 hover:text-coal"
              >
                <IconChat size={18} />
              </a>
            </span>
          </p>
        </div>
      </Container>
    </footer>
  );
}
