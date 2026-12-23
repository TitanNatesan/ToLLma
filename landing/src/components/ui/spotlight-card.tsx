"use client";

// SpotlightCard: cursor-following radial glow + 1px gradient border
// fade-in + 2px lift on hover. Pointer position flows into --mx/--my
// through a damped follow (eased every frame instead of snapping to the
// raw event), so the highlight glides across cards. Tracking listens at
// the document capture phase (reliable under the pinned/stacked
// sections), the element rect is cached on enter/resize, and the rAF
// loop stops once the glow settles or the pointer leaves. Glow strength
// flows through --spot-o so CSS can fade it in/out with the shared iOS
// curve. Reduced-motion / no-JS / touch: static card, no glow tracking,
// no lift.
import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";

/** Per-frame damping toward the pointer (0..1; higher = snappier). */
const FOLLOW = 0.55;
/** Sub-pixel distance at which the follow is considered settled. */
const SETTLE = 0.05;

type FollowState = {
  rect: DOMRect | null;
  active: boolean;
  primed: boolean;
  inside: boolean;
  targetX: number;
  targetY: number;
  currentX: number;
  currentY: number;
  raf: number;
};

export function SpotlightCard({
  children,
  className = "",
  style,
}: {
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const follow = useRef<FollowState>({
    rect: null,
    active: false,
    primed: false,
    inside: false,
    targetX: 0,
    targetY: 0,
    currentX: 0,
    currentY: 0,
    raf: 0,
  });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const s = follow.current;

    const frame = () => {
      s.raf = 0;
      if (!el || !s.rect) return;
      s.currentX += (s.targetX - s.currentX) * FOLLOW;
      s.currentY += (s.targetY - s.currentY) * FOLLOW;
      el.style.setProperty("--mx", `${s.currentX.toFixed(2)}px`);
      el.style.setProperty("--my", `${s.currentY.toFixed(2)}px`);
      const settled =
        Math.abs(s.targetX - s.currentX) < SETTLE &&
        Math.abs(s.targetY - s.currentY) < SETTLE;
      if (!settled || s.active) s.raf = requestAnimationFrame(frame);
    };
    const schedule = () => {
      if (!s.raf) s.raf = requestAnimationFrame(frame);
    };

    const onMove = (event: PointerEvent) => {
      if (event.pointerType === "touch" || prefersReducedMotion()) return;
      const inside = el.contains(event.target as Node);
      if (!inside) {
        if (s.inside) {
          s.inside = false;
          s.active = false;
          el.style.setProperty("--spot-o", "0");
          schedule();
        }
        return;
      }
      if (!s.rect) s.rect = el.getBoundingClientRect();
      if (!s.inside) {
        s.inside = true;
        s.rect = el.getBoundingClientRect();
      }
      s.targetX = event.clientX - s.rect.left;
      s.targetY = event.clientY - s.rect.top;
      if (!s.primed) {
        // Start under the pointer so the glow never flies in from a corner.
        s.currentX = s.targetX;
        s.currentY = s.targetY;
        s.primed = true;
      }
      s.active = true;
      el.style.setProperty("--spot-o", "1");
      schedule();
    };
    const onResize = () => {
      s.rect = el.getBoundingClientRect();
    };

    document.addEventListener("pointermove", onMove, { capture: true, passive: true });
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onResize, { passive: true, capture: true });
    return () => {
      document.removeEventListener("pointermove", onMove, { capture: true });
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onResize, { capture: true });
      if (s.raf) cancelAnimationFrame(s.raf);
      el.style.removeProperty("--mx");
      el.style.removeProperty("--my");
      el.style.removeProperty("--spot-o");
    };
  }, []);

  return (
    <div ref={ref} className={`spotlight ${className}`} style={style}>
      {children}
    </div>
  );
}
