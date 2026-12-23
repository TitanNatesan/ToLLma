import {
  circ,
  fit,
  hull,
  open,
  poly,
  proj,
  ringAt,
  ringSolid,
  r2,
  rrect,
  type BoxSpec,
  type Camera,
  type Project,
  type Ring,
  type SolidPaths,
  type Vec2,
  type Vec3,
} from "@/components/hairline/engine";

/** Mildly rounded box solid using more corner steps than the default 4. */
export function roundedBoxSolid(C: Camera, box: BoxSpec, n = 6): SolidPaths {
  const { x0, y0, x1, y1, z0, z1, r = 2, b = 0.8 } = box;
  const ring = rrect(x0, y0, x1, y1, r, n);
  const inner = rrect(
    x0 + b,
    y0 + b,
    x1 - b,
    y1 - b,
    Math.max(0.3, r - b),
    n,
  );
  return ringSolid(C, ring, inner, z0, z1);
}

/** A circle ring centred at (cx, cy) in world space. */
export function circleRing(cx: number, cy: number, radius: number, n = 28): Ring {
  return circ(radius, n).map((sample) => ({
    ...sample,
    u: sample.u + cx,
    v: sample.v + cy,
  }));
}

/** Short cylinder solid (silhouette + front crease arc). */
export function cylinderSolid(
  C: Camera,
  cx: number,
  cy: number,
  radius: number,
  z0: number,
  z1: number,
  n = 28,
): SolidPaths {
  const outer = circleRing(cx, cy, radius, n);
  const inner = circleRing(cx, cy, Math.max(0.4, radius * 0.62), n);
  return ringSolid(C, outer, inner, z0, z1);
}

/** Projected centre of a world point, for HairlineDot placement. */
export function dotAt(P: Project, x: number, y: number, z: number): Vec2 {
  return P(x, y, z);
}

/** Box bounds around a vertical cylinder, for fit + hit hulls. */
export function circleBox(
  cx: number,
  cy: number,
  radius: number,
  z0: number,
  z1: number,
): BoxSpec {
  return {
    x0: cx - radius,
    y0: cy - radius,
    x1: cx + radius,
    y1: cy + radius,
    z0,
    z1,
    r: radius,
    b: 0.8,
  };
}

function boxCorners(box: BoxSpec, pad = 0): Vec3[] {
  const { x0, y0, x1, y1, z0, z1 } = box;
  const out: Vec3[] = [];
  for (const x of [x0 - pad, x1 + pad]) {
    for (const y of [y0 - pad, y1 + pad]) {
      for (const z of [z0, z1 + pad]) out.push([x, y, z]);
    }
  }
  return out;
}

/** Centres the camera on the projected extent of the given boxes. */
export function fitBoxes(
  C: Camera,
  boxes: readonly BoxSpec[],
  cx = 200,
  cy = 166,
  pad = 0,
): void {
  const pts: Vec3[] = [];
  for (const box of boxes) pts.push(...boxCorners(box, pad));
  fit(C, pts, cx, cy);
}

/** Static rest-pose hit polygon (projected hull) for one or more boxes. */
export function hitPoints(
  C: Camera,
  boxes: readonly BoxSpec[],
  pad = 1.5,
): string {
  const P = proj(C);
  const pts: Vec2[] = [];
  for (const box of boxes) {
    for (const p of boxCorners(box, pad)) pts.push(P(p[0], p[1], p[2]));
  }
  return hull(pts)
    .map(([x, y]) => `${r2(x)},${r2(y)}`)
    .join(" ");
}

/** Ground/air polyline through world points as an open SVG path. */
export function worldPath(P: Project, pts: readonly Vec3[]): string {
  return open(pts.map(([x, y, z]) => P(x, y, z)));
}

/** Closed ring path (e.g. a key bow hole or dial mark) on a world plane. */
export function ringPath(
  P: Project,
  cx: number,
  cy: number,
  radius: number,
  z: number,
  n = 20,
): string {
  return poly(ringAt(P, circleRing(cx, cy, radius, n), z));
}
