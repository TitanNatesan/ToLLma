import {
  circ,
  fit,
  hull,
  open,
  poly,
  proj,
  r2,
  ringSolid,
  rrect,
  type BoxSpec,
  type Camera,
  type Project,
  type SolidPaths,
  type Vec2,
  type Vec3,
} from "@/components/hairline/engine";

/** Mildly rounded box solid with a few more corner steps than boxSolid. */
export function roundedBoxSolid(C: Camera, box: BoxSpec, n = 6): SolidPaths {
  const { x0, y0, x1, y1, z0, z1, r = 2, b = 0.8 } = box;
  const outer = rrect(x0, y0, x1, y1, r, n);
  const inner = rrect(
    x0 + b,
    y0 + b,
    x1 - b,
    y1 - b,
    Math.max(0.3, r - b),
    n,
  );
  return ringSolid(C, outer, inner, z0, z1);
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
  const ring = (r: number) =>
    circ(r, n).map((q) => ({ ...q, u: q.u + cx, v: q.v + cy }));
  return ringSolid(C, ring(radius), ring(Math.max(0.4, radius * 0.62)), z0, z1);
}

/**
 * Design-screen point (at S = 1, az 45, k 0.5, z = 0) to world x/y. Lets a
 * scene lay out its parts in clean screen-space rows/columns while still
 * building every solid from engine geometry.
 */
export function worldAtScreen(sx: number, sy: number): Vec2 {
  const s = Math.SQRT1_2;
  const r = Math.SQRT2;
  return [s * sx + r * sy, r * sy - s * sx];
}

/** Axis-aligned world box whose ground-plane screen centre sits at (sx, sy). */
export function boxAtScreen(
  sx: number,
  sy: number,
  w: number,
  d: number,
  z0: number,
  z1: number,
  r = 3,
  b = 1,
): BoxSpec {
  const [cx, cy] = worldAtScreen(sx, sy);
  return {
    x0: cx - w / 2,
    y0: cy - d / 2,
    x1: cx + w / 2,
    y1: cy + d / 2,
    z0,
    z1,
    r,
    b,
  };
}

/** World centre of a box built with boxAtScreen. */
export function boxCentre(box: BoxSpec): Vec2 {
  return [(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2];
}

function boxCorners(box: BoxSpec): Vec3[] {
  const out: Vec3[] = [];
  for (const x of [box.x0, box.x1]) {
    for (const y of [box.y0, box.y1]) {
      for (const z of [box.z0, box.z1]) out.push([x, y, z]);
    }
  }
  return out;
}

/**
 * Picks the camera scale so the projected bounding box of the boxes fits
 * maxW x maxH, then centres it on (cx, cy). Camera angle stays Cam(45, 0.5).
 */
export function fitDesign(
  C: Camera,
  boxes: readonly BoxSpec[],
  cx = 200,
  cy = 172,
  maxW = 340,
  maxH = 240,
): void {
  const pts: Vec3[] = [];
  for (const box of boxes) pts.push(...boxCorners(box));
  C.S = 1;
  C.ox = 0;
  C.oy = 0;
  const P1 = proj(C);
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of pts) {
    const q = P1(p[0], p[1], p[2]);
    minX = Math.min(minX, q[0]);
    maxX = Math.max(maxX, q[0]);
    minY = Math.min(minY, q[1]);
    maxY = Math.max(maxY, q[1]);
  }
  const w = maxX - minX;
  const h = maxY - minY;
  C.S = w > 0 && h > 0 ? Math.min(maxW / w, maxH / h) : 1;
  fit(C, pts, cx, cy);
}

/** Static rest-pose hit polygon (projected hull) around the rest boxes. */
export function hitPoints(
  C: Camera,
  boxes: readonly BoxSpec[],
  pad = 2,
): string {
  const P = proj(C);
  const boxPts: Vec2[] = [];
  for (const box of boxes) {
    const padded: BoxSpec = {
      ...box,
      x0: box.x0 - pad,
      y0: box.y0 - pad,
      x1: box.x1 + pad,
      y1: box.y1 + pad,
      z1: box.z1 + pad * 0.5,
    };
    for (const p of boxCorners(padded)) boxPts.push(P(p[0], p[1], p[2]));
  }
  return hull(boxPts)
    .map(([x, y]) => `${r2(x)},${r2(y)}`)
    .join(" ");
}

/** Open polyline through world points. */
export function worldPath(P: Project, pts: readonly Vec3[]): string {
  return open(pts.map(([x, y, z]) => P(x, y, z)));
}

/** Ground path through design-screen points (z = 0). */
export function designPath(
  P: Project,
  pts: readonly Vec2[],
  z = 0,
): string {
  return open(
    pts.map(([sx, sy]) => {
      const [x, y] = worldAtScreen(sx, sy);
      return P(x, y, z);
    }),
  );
}

/** Closed flat ring on a ground plane at height z. */
export function ringPath(
  P: Project,
  cx: number,
  cy: number,
  radius: number,
  z: number,
  n = 36,
): string {
  return poly(
    circ(radius, n).map((q) => P(q.u + cx, q.v + cy, z)),
  );
}
