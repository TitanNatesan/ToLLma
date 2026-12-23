/**
 * Geometry ported from @lucasmarkes/hairline kernel (MIT, lucasmarkes/hairline), via the installed hairline-create skill; kernel.js is the source of truth for these formulas.
 *
 * Pure, side-effect-free isometric geometry + path-string builders for the
 * landing page's Hairline scenes. Every figure is drawn in a 400 x 320
 * viewBox. World space is x/y on the ground and z up. At the default camera,
 * Cam(45, 0.5, S), +x runs down to the right and +y down to the left, so the
 * corner with the largest x and y is nearest the viewer: append by ascending
 * x + y, from the far corner (smallest x and y) to it.
 *
 * Usage sketch:
 *   const C = Cam(45, 0.5, 1.62);
 *   fit(C, [[x0, y0, 0], [x1, y1, 16]], 200, 166);
 *   const P = proj(C);
 *   const solid = boxSolid(C, { x0: 0, y0: 0, x1: 60, y1: 40, z0: 0, z1: 24, r: 3, b: 1 });
 *   // solid.sil -> HairlineSolid silhouette; solid.crease -> crease
 */

export type Vec2 = [number, number];
export type Vec3 = [number, number, number];

/** Isometric camera. `az` is radians, `k` = sin(elevation), `S` = scale. */
export interface Camera {
  az: number;
  k: number;
  S: number;
  ox: number;
  oy: number;
}

/** Projects a world point [x, y, z] to screen coordinates [sx, sy]. */
export type Project = (x: number, y: number, z: number) => Vec2;

/** A rounded-ring sample: position (u, v) plus its outward normal (nu, nv). */
export interface Sample {
  u: number;
  v: number;
  nu: number;
  nv: number;
}

export type Ring = Sample[];

/** A rounded solid as two SVG path strings: silhouette and single crease. */
export interface SolidPaths {
  sil: string;
  crease: string;
}

export interface BoxSpec {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  z0: number;
  z1: number;
  /** Corner radius in world units, clamped to half the shorter side. Default 2. */
  r?: number;
  /** Crease inset in world units, under half the shorter side. Default 0.8. */
  b?: number;
}

export const clamp = (v: number, a: number, b: number): number =>
  Math.max(a, Math.min(b, v));

export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

export const rad = (d: number): number => (d * Math.PI) / 180;

/** Rounds to two decimals, matching the kernel's path precision. */
export const r2 = (n: number): number => Math.round(n * 100) / 100;

/** Closed SVG path string from screen points. */
export const poly = (pts: readonly Vec2[]): string =>
  "M" + pts.map((p) => r2(p[0]) + " " + r2(p[1])).join("L") + "Z";

/** One segment between two screen points, as its own subpath. */
export const seg = (a: Vec2, b: Vec2): string =>
  `M${r2(a[0])} ${r2(a[1])}L${r2(b[0])} ${r2(b[1])}`;

/** Open polyline SVG path string from screen points. */
export const open = (pts: readonly Vec2[]): string =>
  pts.length < 2 ? "" : "M" + pts.map((p) => r2(p[0]) + " " + r2(p[1])).join("L");

/** Creates an isometric camera: azimuth in degrees, k = sin(elevation), S = scale. */
export const Cam = (azDeg: number, k: number, S: number): Camera => ({
  az: rad(azDeg),
  k,
  S,
  ox: 0,
  oy: 0,
});

/** Returns P(x, y, z) -> [sx, sy] for the given camera. */
export function proj(C: Camera): Project {
  const c = Math.cos(C.az);
  const s = Math.sin(C.az);
  const zf = Math.sqrt(1 - C.k * C.k);
  return (x, y, z) => {
    const X = x * c - y * s;
    const Y = x * s + y * c;
    return [C.ox + C.S * X, C.oy + C.S * (Y * C.k - z * zf)];
  };
}

/** The world [x, y] under a screen point, on the plane at height z. */
export function unproj(
  C: Camera,
  sx: number,
  sy: number,
  z: number,
): Vec2 {
  const c = Math.cos(C.az);
  const s = Math.sin(C.az);
  const zf = Math.sqrt(1 - C.k * C.k);
  const X = (sx - C.ox) / C.S;
  const Y = ((sy - C.oy) / C.S + z * zf) / C.k;
  return [X * c + Y * s, -X * s + Y * c];
}

/**
 * Centres the projected box of [x, y, z] points on (cx, cy). Call once before
 * proj. It only centres, never scales: choose S by trying values with the most
 * extreme pose in points.
 */
export function fit(
  C: Camera,
  pts: readonly Vec3[],
  cx: number,
  cy: number,
): void {
  C.ox = 0;
  C.oy = 0;
  const P = proj(C);
  let a = 1e9;
  let b = -1e9;
  let c = 1e9;
  let d = -1e9;
  for (const p of pts) {
    const q = P(p[0], p[1], p[2]);
    a = Math.min(a, q[0]);
    b = Math.max(b, q[0]);
    c = Math.min(c, q[1]);
    d = Math.max(d, q[1]);
  }
  C.ox = cx - (a + b) / 2;
  C.oy = cy - (c + d) / 2;
}

/** A rounded rectangle as a ring of samples {u, v, nu, nv}. */
export function rrect(
  u0: number,
  v0: number,
  u1: number,
  v1: number,
  r: number,
  n = 4,
): Ring {
  r = Math.max(0, Math.min(r, (u1 - u0) / 2, (v1 - v0) / 2));
  const out: Ring = [];
  for (const [cu, cv, a0] of [
    [u1 - r, v1 - r, 0],
    [u0 + r, v1 - r, 90],
    [u0 + r, v0 + r, 180],
    [u1 - r, v0 + r, 270],
  ] as const) {
    for (let k = 0; k <= n; k++) {
      const a = rad(a0 + (90 * k) / n);
      const ca = Math.cos(a);
      const sa = Math.sin(a);
      out.push({ u: cu + r * ca, v: cv + r * sa, nu: ca, nv: sa });
    }
  }
  return out;
}

/** A circle as a ring. */
export function circ(R: number, n = 96): Ring {
  const out: Ring = [];
  for (let k = 0; k < n; k++) {
    const a = (k / n) * Math.PI * 2;
    const ca = Math.cos(a);
    const sa = Math.sin(a);
    out.push({ u: R * ca, v: R * sa, nu: ca, nv: sa });
  }
  return out;
}

/** The convex hull of screen points. */
export function hull(input: readonly Vec2[]): Vec2[] {
  const pts = input.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const x = (o: Vec2, a: Vec2, b: Vec2): number =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo: Vec2[] = [];
  const up: Vec2[] = [];
  for (const p of pts) {
    while (lo.length > 1 && x(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) {
      lo.pop();
    }
    lo.push(p);
  }
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i];
    while (up.length > 1 && x(up[up.length - 2], up[up.length - 1], p) <= 0) {
      up.pop();
    }
    up.push(p);
  }
  lo.pop();
  up.pop();
  return lo.concat(up);
}

/** The ring's points projected at height z. */
export const ringAt = (P: Project, ring: Ring, z: number): Vec2[] =>
  ring.map((q) => P(q.u, q.v, z));

/** Returns front(sample): whether a ring sample faces the camera. */
export const facing = (C: Camera): ((q: Sample) => boolean) => {
  const s = Math.sin(C.az);
  const c = Math.cos(C.az);
  return (q) => q.nu * s + q.nv * c >= -1e-6;
};

/** The one cyclic run of samples that pass keep. */
export function run(ring: Ring, keep: (q: Sample) => boolean): Ring {
  const n = ring.length;
  let s = -1;
  for (let i = 0; i < n; i++) {
    if (keep(ring[i]) && !keep(ring[(i + n - 1) % n])) {
      s = i;
      break;
    }
  }
  if (s < 0) return keep(ring[0]) ? ring.slice() : [];
  const out: Ring = [];
  for (let k = 0; k < n && keep(ring[(s + k) % n]); k++) {
    out.push(ring[(s + k) % n]);
  }
  return out;
}

/**
 * A solid standing from z0 to z1, as two path strings: the convex-hull
 * silhouette of the top and base rings, and one dim crease along the camera-
 * facing run of the inner ring at z1. Vertical corners are never drawn.
 */
export function prism(
  P: Project,
  front: (q: Sample) => boolean,
  ring: Ring,
  inner: Ring | null | undefined,
  z0: number,
  z1: number,
): SolidPaths {
  return {
    sil: poly(hull(ringAt(P, ring, z1).concat(ringAt(P, ring, z0)))),
    crease: inner ? open(ringAt(P, run(inner, front), z1)) : "",
  };
}

/**
 * [ring, inner]: a rounded footprint and its crease ring, inset by b. r is cut
 * to half the shorter side. b must stay under half the shorter side or the
 * crease turns inside out.
 */
export const rings = (
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  r: number,
  b: number,
): [Ring, Ring] => [
  rrect(x0, y0, x1, y1, r),
  rrect(x0 + b, y0 + b, x1 - b, y1 - b, Math.max(0.3, r - b)),
];

/**
 * Rounds every vertex of a closed polygon; returns the new points. `radii` is
 * an array, one radius per vertex, each cut to half its shorter edge. n is the
 * steps round each corner (default 4): each vertex becomes n + 1 points.
 */
export function fillet(
  pts: readonly Vec2[],
  rs: readonly number[],
  n = 4,
): Vec2[] {
  const m = pts.length;
  const out: Vec2[] = [];
  for (let i = 0; i < m; i++) {
    const a = pts[(i + m - 1) % m];
    const p = pts[i];
    const b = pts[(i + 1) % m];
    const la = Math.hypot(a[0] - p[0], a[1] - p[1]);
    const lb = Math.hypot(b[0] - p[0], b[1] - p[1]);
    const t = Math.min(rs[i], la / 2, lb / 2);
    const p1: Vec2 = [
      p[0] + ((a[0] - p[0]) / la) * t,
      p[1] + ((a[1] - p[1]) / la) * t,
    ];
    const p2: Vec2 = [
      p[0] + ((b[0] - p[0]) / lb) * t,
      p[1] + ((b[1] - p[1]) / lb) * t,
    ];
    for (let k = 0; k <= n; k++) {
      const s = k / n;
      const w = 1 - s;
      out.push([
        w * w * p1[0] + 2 * w * s * p[0] + s * s * p2[0],
        w * w * p1[1] + 2 * w * s * p[1] + s * s * p2[1],
      ]);
    }
  }
  return out;
}

/** Isometric flat-dot ellipse radii matching the kernel's flatDot sizing. */
export function dotRadii(
  C: Pick<Camera, "S" | "k">,
  r: number,
): { rx: number; ry: number } {
  return { rx: r2(r * C.S), ry: r2(r * C.S * C.k) };
}

/**
 * Convenience: one rounded box solid from two rings. Defaults r = 2 and
 * b = 0.8 world units; keep b under half the shorter side.
 */
export function boxSolid(C: Camera, box: BoxSpec): SolidPaths {
  const { x0, y0, x1, y1, z0, z1, r = 2, b = 0.8 } = box;
  const [ring, inner] = rings(x0, y0, x1, y1, r, b);
  return prism(proj(C), facing(C), ring, inner, z0, z1);
}

/** Convenience: a solid from a prebuilt outer/inner ring pair. */
export function ringSolid(
  C: Camera,
  ring: Ring,
  inner: Ring | null | undefined,
  z0: number,
  z1: number,
): SolidPaths {
  return prism(proj(C), facing(C), ring, inner, z0, z1);
}
