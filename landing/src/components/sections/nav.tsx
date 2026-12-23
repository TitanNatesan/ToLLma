"use client";

// Floating dynamic-island navbar: a centered frosted-glass pill (plain
// Gaussian backdrop blur + translucent cream tint, no liquid/refraction
// layers), detached from the viewport top. Slimmer and visually secondary
// to the hero — compact min-height, tighter gaps, refined type scale,
// hairline border + soft ambient shadow. At the top (or whenever the island
// is hovered / focused / tapped open) it shows everything — wordmark, all
// section links, and Get Started. While scrolled down and idle it collapses
// to just the wordmark, the current scroll-spy section, and Get Started.
// No progress line. The collapse/expand is a smooth FLIP-measured width
// glide (curtain reveal, exact widths, no snapping) plus a crossfade between
// the link row and the section label; the collapsed section label itself
// crossfades/slides out and in when the active section changes. Static full
// nav under reduced motion (no collapse — everything stays visible).
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { MagneticButton } from "@/components/ui/magnetic-button";
import GlassSurface from "@/components/ui/glass-surface";
import { IconClose, IconMenu } from "@/components/ui/icons";
import { useActiveSection, useReducedMotion } from "@/lib/animations";
import { GET_STARTED_URL } from "@/lib/site";
import tollmaInk from "./brand/tollma-mark-ink.png";

// Landing page sections, in page order. The island shows exactly these —
// no app-taxonomy or off-page items. The collapsed island pairs the
// current section label with Get Started (kept as the conversion CTA,
// not a nav item).
const LINKS = [
  { label: "Overview", href: "#top", id: "top" },
  { label: "Manage", href: "#what-we-do", id: "what-we-do" },
  { label: "Workspace", href: "#workspace", id: "workspace" },
  { label: "Outcomes", href: "#outcomes", id: "outcomes" },
  { label: "Platform", href: "#platform", id: "platform" },
  { label: "Providers", href: "#solutions", id: "solutions" },
  { label: "Guides", href: "#knowledge", id: "knowledge" },
];
const OVERVIEW = LINKS[0];

export default function Nav() {
  const [open, setOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [touchOpen, setTouchOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const foldRef = useRef<HTMLDivElement | null>(null);
  const foldW = useRef(0);
  // #top is the whole <main> (always intersecting), so it must NOT be
  // tracked — it would pin the spy. Tracked in page order; Overview and
  // the tail (CTA + footer) resolve via the reading-line fallback below.
  const ids = useMemo(() => LINKS.filter((l) => l.id !== "top").map((l) => l.id), []);
  const active = useActiveSection(ids);
  const reduced = useReducedMotion();
  const [isDesktop, setIsDesktop] = useState(false);

  // Mount gate: the reading-line fallback below reads window.scrollY,
  // which differs between SSR (no window) and a mid-page reload
  // (restored scroll position) — rendering it during hydration
  // mismatches (server says Overview, client says Guides). The first
  // client render mirrors the server; the effect flips the gate and the
  // fallback corrects on the next render.
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    setMounted(true);
  }, []);

  // Current item: the live match, else the last section whose top passed
  // the reading line (Overview above everything, last item past the end).
  // Recomputed whenever the spy fires (scroll-driven), so it stays fresh.
  const current = useMemo(() => {
    const hit = LINKS.find((l) => l.id === active);
    if (hit) return hit;
    if (!mounted) return OVERVIEW;
    const y = window.scrollY + window.innerHeight * 0.4;
    let cur = OVERVIEW;
    for (const l of LINKS) {
      const el = document.getElementById(l.id);
      if (el && el.getBoundingClientRect().top + window.scrollY <= y) cur = l;
      else break;
    }
    return cur;
  }, [active, mounted]);
  // Reduced motion: never collapse — the full nav is always shown.
  const expanded = reduced || !scrolled || hovered || focused || touchOpen || open;

  // Collapsed-label change transition: keep the outgoing label as an
  // inert aria-hidden copy while the incoming link animates in. The state
  // is derived during render so the functional link (href, aria-current)
  // updates in the same commit; reduced motion swaps immediately with no
  // outgoing copy and no animation class.
  const [labelChange, setLabelChange] = useState<{
    id: string;
    prevId: string | null;
    seq: number;
  }>({ id: current.id, prevId: null, seq: 0 });
  if (labelChange.id !== current.id) {
    setLabelChange({
      id: current.id,
      prevId: labelChange.id,
      seq: labelChange.seq + 1,
    });
  }
  const prevLabel = labelChange.prevId
    ? LINKS.find((l) => l.id === labelChange.prevId) ?? null
    : null;

  useEffect(() => {
    let raf = 0;
    let last: boolean | null = null;
    const update = () => {
      raf = 0;
      const isScrolled = (window.scrollY || 0) > 24;
      if (isScrolled !== last) {
        last = isScrolled;
        setScrolled(isScrolled);
      }
      // Any scroll collapses a tap-opened island.
      if (isScrolled) setTouchOpen(false);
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
    };
  }, []);

  // Track the lg breakpoint so the mobile panel closes (and releases its
  // body-scroll lock + tab trap) when the viewport crosses to desktop, and
  // so the hidden collapsed label stops being a duplicate tab stop while
  // the desktop link row is expanded.
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const sync = () => {
      setIsDesktop(mq.matches);
      if (mq.matches) setOpen(false);
    };
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  // FLIP width glide on expand/collapse: animate the fold from its
  // previous settled width to the new content width, then release back
  // to auto. The old width is recorded here — in the same layout effect,
  // before reading the new width — so a mid-animation re-render can never
  // overwrite it with a stale measurement (the old separate recorder ran
  // after every commit, including while a previous inline width was still
  // applied, which collapsed from/to and snapped instead of gliding).
  // Inline width is cleared before measuring so `to` is the natural
  // content width. The outgoing row is display:none so it never inflates
  // the measurement; the incoming row is revealed by the width curtain.
  useLayoutEffect(() => {
    const el = foldRef.current;
    if (!el || reduced) return;
    el.style.width = "";
    const to = el.scrollWidth;
    const from = foldW.current;
    foldW.current = to;
    if (!from || Math.abs(from - to) < 2) return;
    el.style.width = `${from}px`;
    const anim = el.animate(
      [{ width: `${from}px` }, { width: `${to}px` }],
      { duration: 360, easing: "cubic-bezier(0.32, 0.72, 0, 1)" }
    );
    const clear = () => {
      el.style.width = "";
    };
    anim.onfinish = clear;
    return () => {
      try {
        anim.cancel();
      } catch {
        /* noop */
      }
      clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded, current.id]);

  // Mobile panel: Escape closes, Tab stays trapped, focus returns on close.
  useEffect(() => {
    if (!open || isDesktop) return;
    document.body.style.overflow = "hidden";
    panelRef.current
      ?.querySelector<HTMLElement>("a, button")
      ?.focus({ preventScroll: true });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        toggleRef.current?.focus();
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const items = Array.from(
        panelRef.current.querySelectorAll<HTMLElement>("a[href], button")
      ).filter((el) => !el.hasAttribute("disabled"));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = "";
      window.removeEventListener("keydown", onKey);
    };
  }, [open, isDesktop]);

  const hideCollapsedLabel = isDesktop && expanded;

  return (
    <>
      <header className="pointer-events-none fixed inset-x-0 top-2.5 z-50 flex justify-center px-3 sm:top-4 sm:px-4">
        <nav
          aria-label="Primary"
          onMouseEnter={() => setHovered(true)}
          onMouseLeave={() => setHovered(false)}
          onFocus={() => setFocused(true)}
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocused(false);
          }}
          onClick={() => {
            // Touch: tapping the collapsed island expands it.
            if (!expanded) setTouchOpen(true);
          }}
          className={`pointer-events-auto relative flex max-w-full items-center gap-2 rounded-full border border-white/60 px-3 py-2 text-coal shadow-[0_12px_32px_-16px_rgba(23,25,20,0.28),0_2px_8px_-4px_rgba(23,25,20,0.1)] transition-[padding,box-shadow] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] sm:gap-3 sm:px-4 sm:py-2 min-h-[3rem] sm:min-h-[3.25rem] ${
            expanded ? "" : "cursor-pointer"
          }`}
        >
          {/* Normal frosted glass: Gaussian backdrop blur + cream tint. */}
          <div aria-hidden="true" className="absolute inset-0 -z-10 overflow-hidden rounded-full">
            <GlassSurface backgroundOpacity={0.5} blur={5} className="h-full w-full" />
          </div>
          <Link
            href="#top"
            className="flex shrink-0 items-center gap-2"
            aria-label="ToLLma home"
            onClick={() => {
              setTouchOpen(false);
              setOpen(false);
            }}
          >
            {/* Official ToLLma mark (ink version for the glass island). */}
            <img
              src={tollmaInk.src}
              alt=""
              width={26}
              height={26}
              className="size-[26px]"
            />
            <span className="hidden text-[1rem] font-semibold tracking-[-0.01em] min-[400px]:inline sm:text-[1.02rem]">
              ToLLma
            </span>
          </Link>

          {/* Middle fold: full link row when expanded, current-section
              label when collapsed. Width glides via FLIP; contents
              crossfade. On mobile the link row stays hidden and the label
              persists in both states. */}
          <div ref={foldRef} className="island-fold min-w-0">
            <div className="relative">
              <div
                className={`items-center whitespace-nowrap transition-opacity duration-200 ${
                  expanded ? "flex opacity-100 max-lg:hidden" : "hidden"
                }`}
              >
                <ul className="flex items-center gap-0.5 lg:gap-1">
                  {LINKS.map((l) => {
                    const isActive = active === l.id;
                    return (
                      <li key={l.label}>
                        <Link
                          href={l.href}
                          aria-current={isActive ? "location" : undefined}
                          data-active={isActive ? "true" : undefined}
                          onClick={() => {
                            setTouchOpen(false);
                            setOpen(false);
                          }}
                          className={`nav-link nav-link-light nav-link-glass text-[0.9rem] font-medium tracking-[-0.005em] transition-opacity hover:opacity-80 lg:text-[0.93rem] ${
                            isActive ? "text-coal" : "text-coal/70"
                          }`}
                        >
                          {l.label}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </div>
              <span
                data-nav-label=""
                aria-hidden={hideCollapsedLabel ? true : undefined}
                className={`relative inline-flex -my-1 overflow-hidden whitespace-nowrap py-1 transition-opacity duration-200 ${
                  expanded
                    ? "opacity-100 lg:pointer-events-none lg:absolute lg:inset-0 lg:opacity-0"
                    : "opacity-100"
                }`}
              >
                {prevLabel && !reduced && (
                  <span
                    key={`nav-label-out-${labelChange.seq}`}
                    aria-hidden="true"
                    onAnimationEnd={() =>
                      setLabelChange((s) =>
                        s.seq === labelChange.seq ? { ...s, prevId: null } : s
                      )
                    }
                    className="nav-label-out pointer-events-none absolute left-0 top-1 whitespace-nowrap text-[0.9rem] font-medium tracking-[-0.005em] text-coal/75"
                  >
                    {prevLabel.label}
                  </span>
                )}
                <Link
                  key={`${current.id}-${labelChange.seq}`}
                  href={current.href}
                  tabIndex={hideCollapsedLabel ? -1 : undefined}
                  aria-current={active === current.id ? "location" : undefined}
                  onClick={(e) => e.stopPropagation()}
                  className={`relative inline-block max-w-full truncate text-[0.9rem] font-medium tracking-[-0.005em] text-coal/75 ${
                    labelChange.seq > 0 && !reduced ? "nav-label-in" : ""
                  }`}
                >
                  {current.label}
                </Link>
              </span>
            </div>
          </div>

          <MagneticButton strength={5} className="shrink-0">
            <Link
              href={GET_STARTED_URL}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => e.stopPropagation()}
              className="btn-shine inline-flex min-h-11 shrink-0 items-center justify-center rounded-full border border-white/20 bg-coal px-4 py-[0.55rem] text-[0.85rem] font-semibold tracking-[-0.005em] text-cream shadow-[0_2px_10px_rgba(23,25,20,0.25)] transition-transform duration-150 ease-[cubic-bezier(0.32, 0.72, 0, 1)] active:scale-[0.98] sm:px-5 sm:py-[0.6rem] sm:text-[0.875rem]"
            >
              Get Started
            </Link>
          </MagneticButton>

          {/* Mobile menu toggle: fades/slides open only with the island. */}
          <span
            className={`grid transition-[grid-template-columns,opacity,margin] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] lg:hidden ${
              expanded
                ? "ml-0 grid-cols-[1fr] opacity-100"
                : "grid-cols-[0fr] opacity-0"
            }`}
          >
            <span className="min-w-0 overflow-hidden">
              <button
                ref={toggleRef}
                type="button"
                tabIndex={expanded ? 0 : -1}
                className="inline-flex size-11 items-center justify-center rounded-full text-coal"
                aria-expanded={open}
                aria-controls="nav-mobile-panel"
                aria-label={open ? "Close menu" : "Open menu"}
                onClick={(e) => {
                  e.stopPropagation();
                  setOpen((v) => !v);
                }}
              >
                {open ? <IconClose size={20} /> : <IconMenu size={20} />}
              </button>
            </span>
          </span>
        </nav>
      </header>

      {/* Mobile drop-down card, mounted only when the island is expanded. */}
      {expanded && (
        <div
          id="nav-mobile-panel"
          ref={panelRef}
          {...(!open ? { inert: true } : {})}
          className={`fixed inset-x-4 top-[72px] z-50 grid transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] sm:top-[80px] lg:hidden ${
            open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
          }`}
        >
          <div className="overflow-hidden">
            <div
              className={`relative flex flex-col gap-0.5 rounded-3xl p-3 text-coal ${
                open ? undefined : "invisible"
              }`}
            >
              {/* Same frosted glass at near-opaque cream opacity so hero
                  copy cannot bleed through the menu rows. */}
              <div aria-hidden="true" className="absolute inset-0 -z-10 overflow-hidden rounded-3xl">
                <GlassSurface backgroundOpacity={0.95} className="h-full w-full" />
              </div>
              {LINKS.map((l, i) => (
                <Link
                  key={l.label}
                  href={l.href}
                  tabIndex={open ? 0 : -1}
                  onClick={() => setOpen(false)}
                  aria-current={active === l.id ? "location" : undefined}
                  style={{ transitionDelay: open ? `${i * 45}ms` : "0ms" }}
                  className={`flex items-center gap-1.5 rounded-2xl px-3 py-2.5 text-[0.95rem] font-medium transition-[opacity,transform,background-color] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] hover:bg-coal/[0.06] ${
                    open ? "translate-y-0 opacity-100" : "translate-y-2 opacity-0"
                  } ${active === l.id ? "bg-coal/[0.07] text-coal" : "text-coal/70"}`}
                >
                  <span
                    aria-hidden="true"
                    className={`size-1.5 rounded-full bg-coal ${
                      active === l.id ? "opacity-100" : "opacity-0"
                    }`}
                  />
                  {l.label}
                </Link>
              ))}
              <div
                style={{ transitionDelay: open ? `${LINKS.length * 45}ms` : "0ms" }}
                className={`mt-1 flex items-center gap-4 px-3 pt-4 transition-[opacity,transform] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] ${
                  open ? "translate-y-0 opacity-100" : "translate-y-2 opacity-0"
                }`}
              >
                <Link
                  href={GET_STARTED_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => setOpen(false)}
                  className="btn-shine inline-flex min-h-11 flex-1 items-center justify-center rounded-full border border-white/20 bg-coal px-6 py-3 text-[0.95rem] font-semibold text-cream shadow-[0_2px_10px_rgba(23,25,20,0.25)] transition-transform duration-150 ease-[cubic-bezier(0.32, 0.72, 0, 1)] active:scale-[0.98]"
                >
                  Get Started
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}
      <style>{`
        .nav-link-light::after { background: currentColor; }
        .island-fold { overflow: hidden; padding-block: 4px; margin-block: -4px; }
        @keyframes nav-label-in {
          from { opacity: 0; transform: translateY(4px); }
          to { opacity: 1; transform: translateY(0); }
        }
        @keyframes nav-label-out {
          from { opacity: 1; transform: translateY(0); }
          to { opacity: 0; transform: translateY(-4px); }
        }
        .nav-label-in { animation: nav-label-in 240ms var(--ease-out-expo) 60ms both; }
        .nav-label-out { animation: nav-label-out 150ms var(--ease-out-expo) both; }
        @media (prefers-reduced-motion: reduce) {
          header nav, header nav *, #nav-mobile-panel, #nav-mobile-panel * { transition: none !important; animation: none !important; }
          .nav-label-out { display: none !important; }
        }
      `}</style>
    </>
  );
}
