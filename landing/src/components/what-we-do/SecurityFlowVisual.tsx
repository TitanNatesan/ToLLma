"use client";

import {
  Cam,
  proj,
  type BoxSpec,
} from "@/components/hairline/engine";
import {
  HairlineDot,
  HairlinePath,
  HairlineScene,
  HairlineSolid,
} from "@/components/hairline/primitives";
import {
  circleBox,
  cylinderSolid,
  fitBoxes,
  hitPoints,
  ringPath,
  roundedBoxSolid,
  worldPath,
} from "./geometry";
import { hitHandlers } from "./scene-hit";
import { SECURITY_STEPS, SECURITY_DESCRIPTION } from "./visual-data";
import { VisualFrame } from "./VisualFrame";

/* ------------------------------------------------------------------ */
/* Geometry (world units; 400 x 320 viewBox via Cam(45, 0.5, S))       */
/* ------------------------------------------------------------------ */

const C = Cam(45, 0.5, 2.0);

const DISPENSER: BoxSpec = {
  x0: 0,
  y0: 34,
  x1: 50,
  y1: 70,
  z0: 0,
  z1: 8,
  r: 5,
  b: 1.4,
};
const KIOSK: BoxSpec = {
  x0: 9,
  y0: 42,
  x1: 35,
  y1: 62,
  z0: 8,
  z1: 20,
  r: 4,
  b: 1.2,
};
const KEY_BOW = { cx: 21, cy: 52, r: 9.5, z0: 21, z1: 25.5 };
const KEY_SHAFT: BoxSpec = {
  x0: 28,
  y0: 47,
  x1: 57,
  y1: 57,
  z0: 21,
  z1: 25.5,
  r: 2.5,
  b: 1,
};
const KEY_TOOTH_1: BoxSpec = {
  x0: 42,
  y0: 57,
  x1: 46,
  y1: 64,
  z0: 21,
  z1: 24.5,
  r: 1.5,
  b: 0.7,
};
const KEY_TOOTH_2: BoxSpec = {
  x0: 50,
  y0: 57,
  x1: 54,
  y1: 64,
  z0: 21,
  z1: 24.5,
  r: 1.5,
  b: 0.7,
};

const GATE_SILL: BoxSpec = {
  x0: 108,
  y0: 50,
  x1: 124,
  y1: 78,
  z0: 0,
  z1: 2.4,
  r: 1.4,
  b: 0.6,
};
const GATE_POST_A: BoxSpec = {
  x0: 110,
  y0: 42,
  x1: 122,
  y1: 54,
  z0: 0,
  z1: 34,
  r: 3.6,
  b: 1.2,
};
const GATE_POST_B: BoxSpec = {
  x0: 110,
  y0: 74,
  x1: 122,
  y1: 86,
  z0: 0,
  z1: 34,
  r: 3.6,
  b: 1.2,
};
const GATE_LINTEL: BoxSpec = {
  x0: 107,
  y0: 38,
  x1: 125,
  y1: 90,
  z0: 34,
  z1: 43,
  r: 4.5,
  b: 1.4,
};

const VAULT_BODY: BoxSpec = {
  x0: 160,
  y0: 42,
  x1: 208,
  y1: 90,
  z0: 0,
  z1: 32,
  r: 7,
  b: 2.2,
};
const VAULT_LID: BoxSpec = {
  x0: 156,
  y0: 38,
  x1: 212,
  y1: 94,
  z0: 32,
  z1: 39,
  r: 7,
  b: 2,
};
const VAULT_DIAL = { cx: 184, cy: 66, r: 8.5, z0: 39, z1: 45 };

const STOP_BASE: BoxSpec = {
  x0: 96,
  y0: 112,
  x1: 130,
  y1: 138,
  z0: 0,
  z1: 7,
  r: 4,
  b: 1.2,
};
const STOP_BLOCK: BoxSpec = {
  x0: 106,
  y0: 118,
  x1: 120,
  y1: 132,
  z0: 7,
  z1: 27,
  r: 3.5,
  b: 1.2,
};

const KEY_BOW_BOX = circleBox(KEY_BOW.cx, KEY_BOW.cy, KEY_BOW.r, KEY_BOW.z0, KEY_BOW.z1);
const DIAL_BOX = circleBox(VAULT_DIAL.cx, VAULT_DIAL.cy, VAULT_DIAL.r, VAULT_DIAL.z0, VAULT_DIAL.z1);

fitBoxes(
  C,
  [
    DISPENSER,
    KIOSK,
    KEY_BOW_BOX,
    KEY_SHAFT,
    KEY_TOOTH_1,
    KEY_TOOTH_2,
    GATE_SILL,
    GATE_POST_A,
    GATE_POST_B,
    GATE_LINTEL,
    VAULT_BODY,
    VAULT_LID,
    DIAL_BOX,
    STOP_BASE,
    STOP_BLOCK,
  ],
  200,
  166,
  1.5,
);
const P = proj(C);

const SOLID = {
  dispenser: roundedBoxSolid(C, DISPENSER),
  kiosk: roundedBoxSolid(C, KIOSK),
  bow: cylinderSolid(C, KEY_BOW.cx, KEY_BOW.cy, KEY_BOW.r, KEY_BOW.z0, KEY_BOW.z1),
  shaft: roundedBoxSolid(C, KEY_SHAFT),
  tooth1: roundedBoxSolid(C, KEY_TOOTH_1),
  tooth2: roundedBoxSolid(C, KEY_TOOTH_2),
  sill: roundedBoxSolid(C, GATE_SILL),
  postA: roundedBoxSolid(C, GATE_POST_A),
  postB: roundedBoxSolid(C, GATE_POST_B),
  lintel: roundedBoxSolid(C, GATE_LINTEL),
  vaultBody: roundedBoxSolid(C, VAULT_BODY),
  vaultLid: roundedBoxSolid(C, VAULT_LID),
  dial: cylinderSolid(C, VAULT_DIAL.cx, VAULT_DIAL.cy, VAULT_DIAL.r, VAULT_DIAL.z0, VAULT_DIAL.z1, 24),
  stopBase: roundedBoxSolid(C, STOP_BASE),
  stopBlock: roundedBoxSolid(C, STOP_BLOCK),
};

const PATHS = {
  in: worldPath(P, [
    [50, 64, 0],
    [108, 64, 0],
  ]),
  out: worldPath(P, [
    [124, 64, 0],
    [158, 64, 0],
  ]),
  branch: worldPath(P, [
    [138, 64, 0],
    [136, 80, 0],
    [130, 96, 0],
    [126, 112, 0],
  ]),
  slot: worldPath(P, [
    [15, 52, 20],
    [29, 52, 20],
  ]),
  bowHole: ringPath(P, KEY_BOW.cx, KEY_BOW.cy, 3.8, KEY_BOW.z1),
  dialRing: ringPath(P, VAULT_DIAL.cx, VAULT_DIAL.cy, 3.6, VAULT_DIAL.z1),
};

const HITS = {
  issue: hitPoints(
    C,
    [DISPENSER, KIOSK, KEY_BOW_BOX, KEY_SHAFT, KEY_TOOTH_1, KEY_TOOTH_2],
    2.2,
  ),
  scope: hitPoints(C, [GATE_SILL, GATE_POST_A, GATE_POST_B, GATE_LINTEL], 2),
  vault: hitPoints(C, [VAULT_BODY, VAULT_LID, DIAL_BOX], 2.2),
  revoke: hitPoints(C, [STOP_BASE, STOP_BLOCK], 2.2),
};

const DOTS = {
  gate: P(116, 64, 43),
  dial: P(VAULT_DIAL.cx, VAULT_DIAL.cy, VAULT_DIAL.z1),
  stop: P(113, 125, 27),
};

/* ------------------------------------------------------------------ */
/* Presentation                                                        */
/* ------------------------------------------------------------------ */

export function SecurityFlowVisual() {
  return (
    <VisualFrame
      title="Secure"
      description={SECURITY_DESCRIPTION}
      steps={SECURITY_STEPS}
      renderScene={(api) => {
        const active = api.active;
        const issue = active === "issue";
        const scope = active === "scope";
        const vault = active === "vault";
        const revoke = active === "revoke";

        return (
          <HairlineScene theme="paper" className="ww-scene">
            {/* ground guides: painted behind every opaque plate */}
            <HairlinePath
              d={PATHS.in}
              className="ww-guide"
              dashed
              tone="mid"
              active={issue || scope}
              data-ww-path="issue"
            />
            <HairlinePath
              d={PATHS.out}
              className="ww-guide"
              dashed
              tone="mid"
              active={scope || vault}
              data-ww-path="vault"
            />
            <HairlinePath
              d={PATHS.branch}
              className="ww-guide"
              dashed
              tone="coral"
              active={revoke}
              data-ww-path="revoke"
            />

            {/* key dispenser: plinth + kiosk + show-once key token */}
            <HairlineSolid
              {...SOLID.dispenser}
              active={issue}
              raised
              data-ww-solid="issue"
            />
            <HairlineSolid
              {...SOLID.kiosk}
              active={issue}
              raised
              data-ww-solid="issue"
            >
              <HairlinePath d={PATHS.slot} tone="lo" />
            </HairlineSolid>
            <HairlineSolid
              {...SOLID.bow}
              active={issue}
              raised
              data-ww-solid="issue"
            >
              <HairlinePath d={PATHS.bowHole} tone="mid" />
            </HairlineSolid>
            <HairlineSolid
              {...SOLID.shaft}
              active={issue}
              raised
              data-ww-solid="issue"
            />
            <HairlineSolid
              {...SOLID.tooth1}
              active={issue}
              raised
              data-ww-solid="issue"
            />
            <HairlineSolid
              {...SOLID.tooth2}
              active={issue}
              raised
              data-ww-solid="issue"
            />

            {/* scope gate: threshold, two pillars, lintel */}
            <HairlineSolid
              {...SOLID.sill}
              active={scope}
              raised
              data-ww-solid="scope"
            />
            <HairlineSolid
              {...SOLID.postA}
              active={scope}
              raised
              data-ww-solid="scope"
            />
            <HairlineSolid
              {...SOLID.postB}
              active={scope}
              raised
              data-ww-solid="scope"
            />
            <HairlineSolid
              {...SOLID.lintel}
              active={scope}
              raised
              data-ww-solid="scope"
            />
            <HairlineDot
              cx={DOTS.gate[0]}
              cy={DOTS.gate[1]}
              r={1.5}
              camera={C}
              variant={scope ? "dot" : "off"}
            />

            {/* credential vault: body, lid slab, top dial */}
            <HairlineSolid
              {...SOLID.vaultBody}
              active={vault}
              raised
              data-ww-solid="vault"
            />
            <HairlineSolid
              {...SOLID.vaultLid}
              active={vault}
              raised
              data-ww-solid="vault"
            />
            <HairlineSolid
              {...SOLID.dial}
              active={vault}
              raised
              data-ww-solid="vault"
            >
              <HairlinePath d={PATHS.dialRing} tone="mid" />
            </HairlineSolid>
            <HairlineDot
              cx={DOTS.dial[0]}
              cy={DOTS.dial[1]}
              r={1.3}
              camera={C}
              variant={vault ? "dot" : "off"}
            />

            {/* deny / revoke stop */}
            <HairlineSolid
              {...SOLID.stopBase}
              active={revoke}
              raised
              data-ww-solid="revoke"
            />
            <HairlineSolid
              {...SOLID.stopBlock}
              active={revoke}
              raised
              data-ww-solid="revoke"
            />
            <HairlineDot
              cx={DOTS.stop[0]}
              cy={DOTS.stop[1]}
              r={1.8}
              camera={C}
              tone="coral"
            />

            {/* static rest-pose hit targets (never move with the lift) */}
            <path
              className="ww-hit-line"
              d={PATHS.in}
              data-ww-hit="issue"
              {...hitHandlers(api, "issue")}
            />
            <path
              className="ww-hit-line"
              d={PATHS.out}
              data-ww-hit="vault"
              {...hitHandlers(api, "vault")}
            />
            <path
              className="ww-hit-line"
              d={PATHS.branch}
              data-ww-hit="revoke"
              {...hitHandlers(api, "revoke")}
            />
            <polygon
              className="ww-hit"
              points={HITS.issue}
              data-ww-hit="issue"
              {...hitHandlers(api, "issue")}
            />
            <polygon
              className="ww-hit"
              points={HITS.scope}
              data-ww-hit="scope"
              {...hitHandlers(api, "scope")}
            />
            <polygon
              className="ww-hit"
              points={HITS.vault}
              data-ww-hit="vault"
              {...hitHandlers(api, "vault")}
            />
            <polygon
              className="ww-hit"
              points={HITS.revoke}
              data-ww-hit="revoke"
              {...hitHandlers(api, "revoke")}
            />
          </HairlineScene>
        );
      }}
    />
  );
}
