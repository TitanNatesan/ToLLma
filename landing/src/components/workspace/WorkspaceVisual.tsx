"use client";

// Workspace card mini-visuals: six distinct Hairline isometric scenes built on
// the shared engine (Cam/proj/fit/boxSolid) and primitives (HairlineSolid/
// HairlinePath/HairlineDot). Wide 220x120 stage so each composition reads in
// the short card slot. Decorative only (aria-hidden); geometry is static and
// deterministic, so SSR and hydration agree. Ambient stroke motion comes from
// the shared .hl-scene CSS.

import {
  Cam,
  boxSolid,
  fit,
  open,
  proj,
  type BoxSpec,
  type Vec3,
} from "@/components/hairline/engine";
import {
  HairlineDot,
  HairlinePath,
  HairlineSolid,
} from "@/components/hairline/primitives";

export type WorkspaceVisualKind =
  | "chat"
  | "agents"
  | "rag"
  | "tools"
  | "prompts"
  | "memory";

type SceneBox = BoxSpec & { accent?: boolean };

type SceneSpec = {
  boxes: SceneBox[];
  guides: Vec3[][];
  dots: { at: Vec3; accent?: boolean }[];
};

const SCENES: Record<WorkspaceVisualKind, SceneSpec> = {
  // Branching message tree: two incoming turns, two replies, one branch.
  chat: {
    boxes: [
      { x0: 10, y0: 12, x1: 70, y1: 28, z0: 0, z1: 5, r: 4, b: 1.2 },
      { x0: 10, y0: 34, x1: 56, y1: 48, z0: 0, z1: 5, r: 4, b: 1.2 },
      { x0: 108, y0: 18, x1: 190, y1: 34, z0: 0, z1: 5, r: 4, b: 1.2, accent: true },
      { x0: 108, y0: 42, x1: 168, y1: 56, z0: 0, z1: 5, r: 4, b: 1.2 },
    ],
    guides: [
      [[72, 20, 3], [104, 20, 3]],
      [[72, 41, 3], [104, 41, 3]],
      [[50, 48, 3], [50, 62, 0], [108, 62, 0]],
    ],
    dots: [{ at: [145, 26, 5], accent: true }, { at: [50, 62, 0] }],
  },
  // Async run queue feeding a tall worker with an approval gate.
  agents: {
    boxes: [
      { x0: 8, y0: 10, x1: 26, y1: 22, z0: 0, z1: 5, r: 2, b: 0.8 },
      { x0: 8, y0: 28, x1: 26, y1: 40, z0: 0, z1: 5, r: 2, b: 0.8 },
      { x0: 8, y0: 46, x1: 26, y1: 58, z0: 0, z1: 5, r: 2, b: 0.8 },
      { x0: 78, y0: 18, x1: 124, y1: 50, z0: 0, z1: 20, r: 6, b: 1.8 },
      { x0: 70, y0: 10, x1: 132, y1: 58, z0: 20, z1: 26, r: 5, b: 1.6, accent: true },
      { x0: 160, y0: 26, x1: 196, y1: 46, z0: 0, z1: 8, r: 4, b: 1.2 },
    ],
    guides: [
      [[26, 16, 2], [78, 16, 2]],
      [[26, 34, 2], [78, 34, 2]],
      [[26, 52, 2], [78, 52, 2]],
      [[132, 34, 8], [160, 34, 8]],
      [[178, 8, 0], [178, 26, 0]],
    ],
    dots: [{ at: [101, 34, 26], accent: true }, { at: [178, 8, 0] }],
  },
  // Documents -> chunks -> vectors -> retrieved context.
  rag: {
    boxes: [
      { x0: 8, y0: 18, x1: 40, y1: 50, z0: 0, z1: 14, r: 3, b: 1 },
      { x0: 56, y0: 14, x1: 74, y1: 28, z0: 0, z1: 4, r: 2, b: 0.7 },
      { x0: 56, y0: 32, x1: 74, y1: 46, z0: 0, z1: 4, r: 2, b: 0.7 },
      { x0: 56, y0: 50, x1: 74, y1: 64, z0: 0, z1: 4, r: 2, b: 0.7 },
      { x0: 92, y0: 20, x1: 104, y1: 32, z0: 0, z1: 6, r: 2, b: 0.7 },
      { x0: 92, y0: 38, x1: 104, y1: 50, z0: 0, z1: 6, r: 2, b: 0.7 },
      { x0: 92, y0: 56, x1: 104, y1: 68, z0: 0, z1: 6, r: 2, b: 0.7 },
      { x0: 140, y0: 20, x1: 200, y1: 48, z0: 0, z1: 8, r: 5, b: 1.4, accent: true },
    ],
    guides: [
      [[40, 34, 6], [56, 34, 2]],
      [[74, 21, 2], [92, 26, 3]],
      [[74, 39, 2], [92, 44, 3]],
      [[74, 57, 2], [92, 62, 3]],
      [[104, 44, 3], [140, 34, 4]],
    ],
    dots: [
      { at: [98, 26, 6] },
      { at: [98, 44, 6], accent: true },
      { at: [98, 62, 6] },
    ],
  },
  // Endpoint pillars bridged through a tool hub with an egress check.
  tools: {
    boxes: [
      { x0: 10, y0: 20, x1: 34, y1: 44, z0: 0, z1: 18, r: 5, b: 1.6 },
      { x0: 170, y0: 20, x1: 194, y1: 44, z0: 0, z1: 18, r: 5, b: 1.6 },
      { x0: 82, y0: 22, x1: 124, y1: 50, z0: 0, z1: 14, r: 6, b: 1.8, accent: true },
      { x0: 92, y0: 58, x1: 116, y1: 70, z0: 0, z1: 4, r: 4, b: 1 },
    ],
    guides: [
      [[34, 32, 8], [82, 32, 8]],
      [[124, 36, 8], [170, 36, 8]],
      [[103, 50, 6], [103, 58, 4]],
    ],
    dots: [{ at: [103, 36, 14], accent: true }, { at: [103, 64, 4] }],
  },
  // Versioned prompt plates beside an eval score matrix.
  prompts: {
    boxes: [
      { x0: 24, y0: 20, x1: 96, y1: 44, z0: 0, z1: 4, r: 3, b: 1 },
      { x0: 30, y0: 26, x1: 102, y1: 50, z0: 4, z1: 8, r: 3, b: 1 },
      { x0: 36, y0: 32, x1: 108, y1: 56, z0: 8, z1: 12, r: 3, b: 1, accent: true },
      { x0: 140, y0: 40, x1: 152, y1: 52, z0: 0, z1: 10, r: 2, b: 0.7 },
      { x0: 158, y0: 36, x1: 170, y1: 52, z0: 0, z1: 18, r: 2, b: 0.7 },
      { x0: 176, y0: 28, x1: 188, y1: 52, z0: 0, z1: 26, r: 2, b: 0.7 },
    ],
    guides: [[[108, 44, 6], [140, 44, 6]]],
    dots: [{ at: [182, 40, 26] }],
  },
  // Scoped memory nodes joined to a trace timeline.
  memory: {
    boxes: [
      { x0: 12, y0: 20, x1: 36, y1: 40, z0: 0, z1: 10, r: 3, b: 1 },
      { x0: 82, y0: 30, x1: 106, y1: 50, z0: 0, z1: 10, r: 3, b: 1, accent: true },
      { x0: 152, y0: 18, x1: 176, y1: 38, z0: 0, z1: 10, r: 3, b: 1 },
      { x0: 12, y0: 58, x1: 50, y1: 66, z0: 0, z1: 3, r: 1.5, b: 0.5 },
      { x0: 58, y0: 58, x1: 104, y1: 66, z0: 0, z1: 3, r: 1.5, b: 0.5 },
      { x0: 112, y0: 58, x1: 150, y1: 66, z0: 0, z1: 3, r: 1.5, b: 0.5 },
      { x0: 158, y0: 58, x1: 196, y1: 66, z0: 0, z1: 3, r: 1.5, b: 0.5 },
    ],
    guides: [
      [[36, 30, 5], [82, 30, 5]],
      [[106, 40, 5], [152, 28, 5]],
      [[24, 66, 1], [24, 78, 0], [184, 78, 0], [184, 66, 1]],
    ],
    dots: [
      { at: [94, 40, 10], accent: true },
      { at: [24, 78, 0] },
      { at: [184, 78, 0] },
    ],
  },
};

type BuiltScene = {
  camera: ReturnType<typeof Cam>;
  solids: { sil: string; crease: string; accent: boolean; sort: number }[];
  guides: string[];
  dots: { x: number; y: number; accent: boolean }[];
};

function build(kind: WorkspaceVisualKind): BuiltScene {
  const spec = SCENES[kind];
  const camera = Cam(45, 0.5, 1);
  const extremes: Vec3[] = [];
  for (const box of spec.boxes) {
    for (const z of [box.z0, box.z1]) {
      extremes.push(
        [box.x0, box.y0, z],
        [box.x1, box.y0, z],
        [box.x1, box.y1, z],
        [box.x0, box.y1, z],
      );
    }
  }
  fit(camera, extremes, 110, 60);
  const P = proj(camera);
  const solids = spec.boxes
    .map((box, index) => {
      const solid = boxSolid(camera, box);
      return {
        sil: solid.sil,
        crease: solid.crease,
        accent: box.accent === true,
        sort: box.x0 + box.y0 + index * 0.001,
      };
    })
    .sort((a, b) => a.sort - b.sort);
  return {
    camera,
    solids,
    guides: spec.guides.map((guide) =>
      open(guide.map(([x, y, z]) => P(x, y, z))),
    ),
    dots: spec.dots.map((dot) => {
      const [x, y] = P(...dot.at);
      return { x, y, accent: dot.accent === true };
    }),
  };
}

const BUILT = Object.fromEntries(
  (Object.keys(SCENES) as WorkspaceVisualKind[]).map((kind) => [kind, build(kind)]),
) as Record<WorkspaceVisualKind, BuiltScene>;

export function WorkspaceVisual({ kind }: { kind: WorkspaceVisualKind }) {
  const scene = BUILT[kind];
  return (
    <svg
      viewBox="0 0 220 120"
      className="hl-scene hl-theme-paper ws-hl"
      aria-hidden="true"
    >
      {scene.guides.map((d, i) => (
        <HairlinePath key={`g-${i}`} d={d} dashed tone="lo" />
      ))}
      {scene.solids.map((solid, i) => (
        <HairlineSolid
          key={`s-${i}`}
          sil={solid.sil}
          crease={solid.crease}
          active={solid.accent}
          muted={!solid.accent}
        />
      ))}
      {scene.dots.map((dot, i) => (
        <HairlineDot
          key={`d-${i}`}
          cx={dot.x}
          cy={dot.y}
          r={1.6}
          camera={scene.camera}
          tone={dot.accent ? "mint" : undefined}
          variant={dot.accent ? "dot" : "off"}
        />
      ))}
    </svg>
  );
}
