"use client";

import { useState, type ReactNode } from "react";
import type { GuideIconKey, GuideMeta } from "./guide-data";

export interface GuideSceneApi {
  /** Hovered part id, or null at rest (the illustration's rest mark). */
  active: string | null;
  hover: (part: string) => void;
  unhover: (part: string) => void;
}

export interface GuideIllustrationProps {
  guide: GuideMeta;
  /** Render prop for the Hairline scene; hit shapes call api.hover/unhover. */
  children: (api: GuideSceneApi) => ReactNode;
}

/** Small pixel-grid glyphs echoing the Nominal editorial icon chips. */
function GuideIcon({ name }: { name: GuideIconKey }) {
  const common = {
    width: 18,
    height: 18,
    viewBox: "0 0 34 34",
    fill: "none",
    "aria-hidden": true as const,
  };
  if (name === "route") {
    return (
      <svg {...common}>
        <rect x="2" y="14" width="12" height="6" fill="#171914" />
        <rect x="14" y="8" width="6" height="18" fill="#171914" />
        <rect x="20" y="14" width="12" height="6" fill="#171914" />
        <rect x="24" y="8" width="6" height="6" fill="#171914" />
        <rect x="24" y="22" width="6" height="6" fill="#171914" />
      </svg>
    );
  }
  if (name === "check") {
    return (
      <svg {...common}>
        <rect x="7" y="4" width="20" height="8" fill="#171914" />
        <rect x="7" y="14" width="12" height="6" fill="#171914" />
        <rect x="7" y="22" width="16" height="6" fill="#171914" />
        <rect x="21" y="14" width="6" height="6" fill="#171914" />
      </svg>
    );
  }
  return (
    <svg {...common}>
      <rect
        x="11"
        y="11"
        width="12"
        height="12"
        fill="#171914"
        transform="rotate(45 17 17)"
      />
      <rect x="23" y="5" width="6" height="6" fill="#171914" />
    </svg>
  );
}

/**
 * Editorial header band for a guide card: pastel plate + subtle dot grid,
 * a small white icon chip, a pointer-only HTML readout pill, and the Hairline
 * scene filling a fixed-height frame. The SVG is decorative (aria-hidden via
 * HairlineScene); the sr-only figcaption carries the illustration meaning.
 */
export function GuideIllustration({ guide, children }: GuideIllustrationProps) {
  const [hovered, setHovered] = useState<{
    part: string;
    readout: string;
  } | null>(null);

  const active = hovered?.part ?? null;
  const readout = hovered?.readout ?? guide.readoutDefault;

  const api: GuideSceneApi = {
    active,
    hover: (part) => {
      setHovered({ part, readout: guide.parts[part] ?? part });
    },
    unhover: (part) => {
      setHovered((current) => (current?.part === part ? null : current));
    },
  };

  return (
    <figure
      className="gi-illus"
      style={{ backgroundColor: guide.base }}
      data-guide-illus={guide.illustration}
      data-guide-theme={guide.theme}
    >
      <span className="gi-illus__texture" aria-hidden="true" />
      <span className="gi-chip" aria-hidden="true">
        <GuideIcon name={guide.icon} />
      </span>
      <span className="gi-readout" aria-hidden="true" data-guide-readout>
        {readout}
      </span>
      <div className="gi-stage">{children(api)}</div>
      <figcaption className="sr-only">{guide.description}</figcaption>
    </figure>
  );
}
