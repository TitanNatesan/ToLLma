import type { CSSProperties, ReactNode } from "react";

// Simple frosted-glass material for the nav island and mobile panel:
// translucent cream tint over a Gaussian backdrop blur. No SVG
// displacement filter, no WebGL canvas, no sheen/refraction layers.
export type GlassSurfaceProps = {
  children?: ReactNode;
  /** 0–1 cream tint alpha over the blurred backdrop. */
  backgroundOpacity?: number;
  /** Backdrop Gaussian blur radius in px. */
  blur?: number;
  className?: string;
  style?: CSSProperties;
};

export default function GlassSurface({
  children,
  backgroundOpacity = 0.72,
  blur = 5,
  className = "",
  style,
}: GlassSurfaceProps) {
  return (
    <div
      className={className}
      style={{
        backgroundColor: `rgba(247, 247, 238, ${backgroundOpacity})`,
        WebkitBackdropFilter: `blur(${blur}px) saturate(1.6)`,
        backdropFilter: `blur(${blur}px) saturate(1.6)`,
        ...style,
      }}
    >
      {children}
    </div>
  );
}
