/**
 * SSR-safe React SVG primitives for Hairline-style isometric scenes.
 *
 * No "use client": these are pure presentational components. Client parents
 * pass pointer/click handlers and `active` state as props. Visual conventions
 * follow @lucasmarkes/hairline: rounded solids are a silhouette plus one dim
 * crease, the stroke is the only highlight, no words live inside the SVG, and
 * rest is a composed frame. Styling lives in globals.css under `.hl-scene`.
 *
 * Usage sketch:
 *   const C = Cam(45, 0.5, 1.62);
 *   fit(C, [[0, 0, 0], [60, 40, 24]], 200, 166);
 *   const box = boxSolid(C, { x0: 0, y0: 0, x1: 60, y1: 40, z0: 0, z1: 24 });
 *   <HairlineScene theme="paper" label="A box">
 *     <HairlineSolid sil={box.sil} crease={box.crease} raised />
 *   </HairlineScene>
 */

import type { ReactNode, SVGProps } from "react";
import { dotRadii, r2, type Camera } from "./engine";

export type HairlineTheme =
  | "paper"
  | "night"
  | "butter"
  | "warm"
  | "neutral"
  | "transparent";

function joinClass(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export interface HairlineSceneProps
  extends Omit<SVGProps<SVGSVGElement>, "viewBox" | "className"> {
  /** Palette tokens applied as `hl-theme-*` on the scene. Default "paper". */
  theme?: HairlineTheme;
  /** Accessible name. When omitted the scene is decorative (`aria-hidden`). */
  label?: string;
  className?: string;
  children?: ReactNode;
}

/**
 * 400 x 320 Hairline stage. Scroll/overflow safe: sized by CSS width 100%,
 * height auto, overflow visible, touch-action pan-y.
 */
export function HairlineScene({
  theme = "paper",
  label,
  className,
  children,
  ...rest
}: HairlineSceneProps) {
  const a11y = label
    ? { role: "img" as const, "aria-label": label }
    : { "aria-hidden": true as const };
  return (
    <svg
      viewBox="0 0 400 320"
      className={joinClass("hl-scene", `hl-theme-${theme}`, className)}
      {...a11y}
      {...rest}
    >
      {children}
    </svg>
  );
}

export interface HairlineSolidProps
  extends Omit<SVGProps<SVGGElement>, "children" | "className"> {
  /** Closed silhouette path (from prism/boxSolid/ringSolid `.sil`). */
  sil: string;
  /** Optional top crease path (`.crease`); rendered as a single dim line. */
  crease?: string | null;
  /** Highlight the silhouette stroke (`hi`); the crease stays dim. */
  active?: boolean;
  /** Dial the silhouette back to the low-contrast stroke. */
  muted?: boolean;
  /** Alias of `muted`. */
  dim?: boolean;
  /** Enable the subtle CSS hover/active lift (motion-safe only). */
  raised?: boolean;
  /** Alias of `raised`, for clickable solids with parent pointer handlers. */
  interactive?: boolean;
  className?: string;
  /** Extra marks (dots, seams) painted inside the solid's group. */
  children?: ReactNode;
}

/**
 * One rounded solid: an opaque plate silhouette plus an optional single dim
 * crease. Remaining `<g>` props (onPointerEnter, onClick, data-*, tabIndex,
 * role...) pass through so client parents can wire interaction.
 */
export function HairlineSolid({
  sil,
  crease,
  active = false,
  muted = false,
  dim = false,
  raised = false,
  interactive = false,
  className,
  children,
  ...rest
}: HairlineSolidProps) {
  return (
    <g
      className={joinClass(
        "hl-solid",
        (raised || interactive) && "hl-raise",
        active && "hl-active",
        (muted || dim) && "hl-dim",
        className,
      )}
      {...rest}
    >
      <path className={joinClass("sil", active && "hi")} d={sil} />
      {crease ? <path className="nf lo" d={crease} /> : null}
      {children}
    </g>
  );
}

export type HairlineTone =
  | "sil"
  | "lo"
  | "hi"
  | "mid"
  | "coral"
  | "amber"
  | "mint"
  | "peri";

export type HairlineSemantic = "coral" | "amber" | "mint" | "peri";

function toneClass(tone: HairlineTone): string {
  return tone === "coral" || tone === "amber" || tone === "mint" || tone === "peri"
    ? `hl-${tone}`
    : tone;
}

export interface HairlinePathProps
  extends Omit<SVGProps<SVGPathElement>, "className"> {
  /** SVG path data (from poly/open/seg or custom geometry). */
  d: string;
  /** Stroke role. Default "sil". Semantic tones map to `hl-*` classes. */
  tone?: HairlineTone;
  /** Switch the stroke to the bright `hi` token. */
  active?: boolean;
  /** Add the kernel's dashed-guide class. */
  dashed?: boolean;
  /** Fill with the opaque plate colour and drop the stroke (`fo`). */
  filled?: boolean;
  className?: string;
}

/**
 * Stroke/guide/dash path. Paths default to fill none; use `filled` for an
 * opaque plate shape, or compose several `d` segments in one path string.
 */
export function HairlinePath({
  d,
  tone = "sil",
  active = false,
  dashed = false,
  filled = false,
  className,
  ...rest
}: HairlinePathProps) {
  return (
    <path
      d={d}
      className={joinClass(
        "hl-path",
        active ? "hi" : toneClass(tone),
        dashed && "dash",
        filled && "fo",
        className,
      )}
      {...rest}
    />
  );
}

export type HairlineDotVariant = "dot" | "m" | "off";

export interface HairlineDotProps
  extends Omit<SVGProps<SVGEllipseElement>, "cx" | "cy" | "rx" | "ry" | "className"> {
  /** Screen x in viewBox units. */
  cx: number;
  /** Screen y in viewBox units. */
  cy: number;
  /** World-plane radius before projection. */
  r: number;
  /** Camera S/k used by dotRadii; pass the scene's Camera. */
  camera: Pick<Camera, "S" | "k">;
  /** Bright dot ("dot", default), medium ("m"), or dim ("off"). */
  variant?: HairlineDotVariant;
  /** Optional semantic fill token: coral, amber, mint or peri. */
  tone?: HairlineSemantic;
  className?: string;
}

/**
 * Isometric flat dot ellipse (`rx = r*S`, `ry = r*S*k`) using the Hairline
 * `dot`, `dot m`, `dot off` classes. Project its position with P(x, y, z).
 */
export function HairlineDot({
  cx,
  cy,
  r,
  camera,
  variant = "dot",
  tone,
  className,
  ...rest
}: HairlineDotProps) {
  const { rx, ry } = dotRadii(camera, r);
  return (
    <ellipse
      cx={r2(cx)}
      cy={r2(cy)}
      rx={rx}
      ry={ry}
      className={joinClass(
        "dot",
        variant === "m" && "m",
        variant === "off" && "off",
        tone && `hl-${tone}`,
        className,
      )}
      {...rest}
    />
  );
}
