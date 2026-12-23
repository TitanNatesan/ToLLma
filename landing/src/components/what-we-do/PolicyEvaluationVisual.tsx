"use client";

import { Cam, proj, type BoxSpec } from "@/components/hairline/engine";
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
  roundedBoxSolid,
  worldPath,
} from "./geometry";
import { hitHandlers } from "./scene-hit";
import { POLICY_DESCRIPTION, POLICY_STEPS } from "./visual-data";
import { VisualFrame } from "./VisualFrame";

/* ------------------------------------------------------------------ */
/* Geometry                                                            */
/* ------------------------------------------------------------------ */

const C = Cam(45, 0.5, 1.9);

const REQUEST_PLINTH: BoxSpec = {
  x0: 0,
  y0: 44,
  x1: 34,
  y1: 74,
  z0: 0,
  z1: 8,
  r: 4.5,
  b: 1.3,
};
const REQUEST_TOKEN: BoxSpec = {
  x0: 10,
  y0: 52,
  x1: 24,
  y1: 66,
  z0: 8,
  z1: 21,
  r: 3,
  b: 1,
};

const BUDGET_BASE: BoxSpec = {
  x0: 44,
  y0: 40,
  x1: 98,
  y1: 84,
  z0: 0,
  z1: 5,
  r: 4.5,
  b: 1.3,
};
const COIN = { cx: 66, cy: 62, r: 14.5, zs: [5, 11, 17, 23] };
const CLAMP_BAR: BoxSpec = {
  x0: 59,
  y0: 36,
  x1: 73,
  y1: 88,
  z0: 23,
  z1: 29.5,
  r: 3.5,
  b: 1.2,
};

const GATE_SILL: BoxSpec = {
  x0: 122,
  y0: 50,
  x1: 140,
  y1: 82,
  z0: 0,
  z1: 2.2,
  r: 1.2,
  b: 0.6,
};
const GATE_POST_A: BoxSpec = {
  x0: 124,
  y0: 36,
  x1: 138,
  y1: 50,
  z0: 0,
  z1: 44,
  r: 4,
  b: 1.3,
};
const GATE_POST_B: BoxSpec = {
  x0: 124,
  y0: 82,
  x1: 138,
  y1: 96,
  z0: 0,
  z1: 44,
  r: 4,
  b: 1.3,
};
const GATE_LINTEL: BoxSpec = {
  x0: 120,
  y0: 32,
  x1: 142,
  y1: 100,
  z0: 44,
  z1: 54,
  r: 5,
  b: 1.6,
};

const ALLOW_TRAY: BoxSpec = {
  x0: 148,
  y0: 0,
  x1: 182,
  y1: 26,
  z0: 0,
  z1: 6,
  r: 4,
  b: 1.2,
};
const ALLOW_TOKEN: BoxSpec = {
  x0: 158,
  y0: 6,
  x1: 172,
  y1: 20,
  z0: 6,
  z1: 19,
  r: 3,
  b: 1,
};
const WARN_TRAY: BoxSpec = {
  x0: 176,
  y0: 54,
  x1: 210,
  y1: 80,
  z0: 0,
  z1: 6,
  r: 4,
  b: 1.2,
};
const WARN_FIN: BoxSpec = {
  x0: 184,
  y0: 61,
  x1: 202,
  y1: 67,
  z0: 6,
  z1: 24,
  r: 2,
  b: 0.9,
};
const BLOCK_TRAY: BoxSpec = {
  x0: 232,
  y0: 96,
  x1: 266,
  y1: 122,
  z0: 0,
  z1: 7,
  r: 4,
  b: 1.2,
};
const BLOCK_POST: BoxSpec = {
  x0: 242,
  y0: 103,
  x1: 256,
  y1: 115,
  z0: 7,
  z1: 26,
  r: 3.5,
  b: 1.2,
};

const COIN_BOX = circleBox(COIN.cx, COIN.cy, COIN.r, COIN.zs[0], COIN.zs[3]);

fitBoxes(
  C,
  [
    REQUEST_PLINTH,
    REQUEST_TOKEN,
    BUDGET_BASE,
    COIN_BOX,
    CLAMP_BAR,
    GATE_SILL,
    GATE_POST_A,
    GATE_POST_B,
    GATE_LINTEL,
    ALLOW_TRAY,
    ALLOW_TOKEN,
    WARN_TRAY,
    WARN_FIN,
    BLOCK_TRAY,
    BLOCK_POST,
  ],
  200,
  166,
  1.5,
);
const P = proj(C);

const SOLID = {
  requestPlinth: roundedBoxSolid(C, REQUEST_PLINTH),
  requestToken: roundedBoxSolid(C, REQUEST_TOKEN),
  budgetBase: roundedBoxSolid(C, BUDGET_BASE),
  coins: [0, 1, 2].map((i) =>
    cylinderSolid(C, COIN.cx, COIN.cy, COIN.r, COIN.zs[i], COIN.zs[i + 1], 28),
  ),
  clampBar: roundedBoxSolid(C, CLAMP_BAR),
  sill: roundedBoxSolid(C, GATE_SILL),
  postA: roundedBoxSolid(C, GATE_POST_A),
  postB: roundedBoxSolid(C, GATE_POST_B),
  lintel: roundedBoxSolid(C, GATE_LINTEL),
  allowTray: roundedBoxSolid(C, ALLOW_TRAY),
  allowToken: roundedBoxSolid(C, ALLOW_TOKEN),
  warnTray: roundedBoxSolid(C, WARN_TRAY),
  warnFin: roundedBoxSolid(C, WARN_FIN),
  blockTray: roundedBoxSolid(C, BLOCK_TRAY),
  blockPost: roundedBoxSolid(C, BLOCK_POST),
};

const PATHS = {
  entry1: worldPath(P, [
    [34, 60, 0],
    [44, 62, 0],
  ]),
  entry2: worldPath(P, [
    [88, 61, 0],
    [105, 62, 0],
    [122, 64, 0],
  ]),
  trunk: worldPath(P, [
    [140, 66, 0],
    [152, 66, 0],
  ]),
  allow: worldPath(P, [
    [152, 66, 0],
    [155, 46, 0],
    [162, 26, 0],
  ]),
  warn: worldPath(P, [
    [152, 66, 0],
    [160, 67, 0],
    [176, 68, 0],
  ]),
  block: worldPath(P, [
    [152, 66, 0],
    [174, 78, 0],
    [206, 92, 0],
    [232, 108, 0],
  ]),
};

const PINS = [44, 54, 64, 74, 84].map((y) => P(131, y, 54));
const DOTS = {
  clamp: P(66, 62, 29.5),
  allow: P(154, 20, 6),
  warn: P(183, 73, 6),
  block: P(238, 116, 7),
  fork: P(152, 66, 0),
};

const HITS = {
  request: hitPoints(C, [REQUEST_PLINTH, REQUEST_TOKEN], 2.2),
  budget: hitPoints(C, [BUDGET_BASE, COIN_BOX, CLAMP_BAR], 2),
  hooks: hitPoints(C, [GATE_SILL, GATE_POST_A, GATE_POST_B, GATE_LINTEL], 2),
  allow: hitPoints(C, [ALLOW_TRAY, ALLOW_TOKEN], 2),
  warn: hitPoints(C, [WARN_TRAY, WARN_FIN], 2),
  block: hitPoints(C, [BLOCK_TRAY, BLOCK_POST], 2),
};

/* ------------------------------------------------------------------ */
/* Presentation                                                        */
/* ------------------------------------------------------------------ */

export function PolicyEvaluationVisual() {
  return (
    <VisualFrame
      title="Govern"
      description={POLICY_DESCRIPTION}
      steps={POLICY_STEPS}
      renderScene={(api) => {
        const active = api.active;
        const request = active === "request";
        const budget = active === "budget";
        const hooks = active === "hooks";
        const outcomes = active === "outcomes";
        const allow = active === "allow";
        const warn = active === "warn";
        const block = active === "block";
        const fork = outcomes || allow || warn || block;

        return (
          <HairlineScene theme="paper" className="ww-scene">
            {/* ground guides */}
            <HairlinePath
              d={PATHS.entry1}
              className="ww-guide"
              dashed
              tone="mid"
              active={request || budget}
            />
            <HairlinePath
              d={PATHS.entry2}
              className="ww-guide"
              dashed
              tone="mid"
              active={budget || hooks}
            />
            <HairlinePath
              d={PATHS.trunk}
              className="ww-guide"
              dashed
              tone="mid"
              active={hooks || fork}
            />
            <HairlinePath
              d={PATHS.allow}
              className="ww-guide"
              dashed
              tone="mid"
              active={outcomes || allow}
              data-ww-path="allow"
            />
            <HairlinePath
              d={PATHS.warn}
              className="ww-guide"
              dashed
              tone="mid"
              active={outcomes || warn}
              data-ww-path="warn"
            />
            <HairlinePath
              d={PATHS.block}
              className="ww-guide"
              dashed
              tone="coral"
              active={outcomes || block}
              data-ww-path="block"
            />

            {/* request token + plinth */}
            <HairlineSolid
              {...SOLID.requestPlinth}
              active={request}
              raised
              data-ww-solid="request"
            />
            <HairlineSolid
              {...SOLID.requestToken}
              active={request}
              raised
              data-ww-solid="request"
            />

            {/* budget hold: plinth, clamped coin stack, clamp bar */}
            <HairlineSolid
              {...SOLID.budgetBase}
              active={budget}
              raised
              data-ww-solid="budget"
            />
            {SOLID.coins.map((coin, i) => (
              <HairlineSolid
                key={i}
                {...coin}
                active={budget}
                raised
                data-ww-solid="budget"
              />
            ))}
            <HairlineSolid
              {...SOLID.clampBar}
              active={budget}
              raised
              data-ww-solid="budget"
            />
            <HairlineDot
              cx={DOTS.clamp[0]}
              cy={DOTS.clamp[1]}
              r={1.4}
              camera={C}
              variant={budget ? "dot" : "off"}
            />

            {/* guardrail gate: threshold, pillars, lintel, evaluator pins */}
            <HairlineSolid
              {...SOLID.sill}
              active={hooks}
              raised
              data-ww-solid="hooks"
            />
            <HairlineSolid
              {...SOLID.postA}
              active={hooks}
              raised
              data-ww-solid="hooks"
            />
            <HairlineSolid
              {...SOLID.postB}
              active={hooks}
              raised
              data-ww-solid="hooks"
            />
            <HairlineSolid
              {...SOLID.lintel}
              active={hooks}
              raised
              data-ww-solid="hooks"
            />
            {PINS.map((pin, i) => (
              <HairlineDot
                key={i}
                cx={pin[0]}
                cy={pin[1]}
                r={1.9}
                camera={C}
                variant={hooks ? (i === 2 ? "dot" : "m") : "off"}
              />
            ))}
            <HairlineDot
              cx={DOTS.fork[0]}
              cy={DOTS.fork[1]}
              r={1.6}
              camera={C}
              variant={outcomes ? "dot" : "off"}
            />

            {/* outcome trays */}
            <HairlineSolid
              {...SOLID.allowTray}
              active={allow}
              raised
              data-ww-solid="allow"
            />
            <HairlineSolid
              {...SOLID.allowToken}
              active={allow}
              raised
              data-ww-solid="allow"
            />
            <HairlineDot
              cx={DOTS.allow[0]}
              cy={DOTS.allow[1]}
              r={2}
              camera={C}
              tone="mint"
            />

            <HairlineSolid
              {...SOLID.warnTray}
              active={warn}
              raised
              data-ww-solid="warn"
            />
            <HairlineSolid
              {...SOLID.warnFin}
              active={warn}
              raised
              data-ww-solid="warn"
            />
            <HairlineDot
              cx={DOTS.warn[0]}
              cy={DOTS.warn[1]}
              r={2}
              camera={C}
              tone="amber"
            />

            <HairlineSolid
              {...SOLID.blockTray}
              active={block}
              raised
              data-ww-solid="block"
            />
            <HairlineSolid
              {...SOLID.blockPost}
              active={block}
              raised
              data-ww-solid="block"
            />
            <HairlineDot
              cx={DOTS.block[0]}
              cy={DOTS.block[1]}
              r={2}
              camera={C}
              tone="coral"
            />

            {/* static rest-pose hit targets */}
            <path
              className="ww-hit-line"
              d={PATHS.allow}
              data-ww-hit="allow"
              {...hitHandlers(api, "allow", {
                readout: "Policy: Monitor / allow",
                select: "outcomes",
              })}
            />
            <path
              className="ww-hit-line"
              d={PATHS.warn}
              data-ww-hit="warn"
              {...hitHandlers(api, "warn", {
                readout: "Policy: Warn",
                select: "outcomes",
              })}
            />
            <path
              className="ww-hit-line"
              d={PATHS.block}
              data-ww-hit="block"
              {...hitHandlers(api, "block", {
                readout: "Policy: Block",
                select: "outcomes",
              })}
            />
            <polygon
              className="ww-hit"
              points={HITS.request}
              data-ww-hit="request"
              {...hitHandlers(api, "request")}
            />
            <polygon
              className="ww-hit"
              points={HITS.budget}
              data-ww-hit="budget"
              {...hitHandlers(api, "budget")}
            />
            <polygon
              className="ww-hit"
              points={HITS.hooks}
              data-ww-hit="hooks"
              {...hitHandlers(api, "hooks")}
            />
            <polygon
              className="ww-hit"
              points={HITS.allow}
              data-ww-hit="allow"
              {...hitHandlers(api, "allow", {
                readout: "Policy: Monitor / allow",
                select: "outcomes",
              })}
            />
            <polygon
              className="ww-hit"
              points={HITS.warn}
              data-ww-hit="warn"
              {...hitHandlers(api, "warn", {
                readout: "Policy: Warn",
                select: "outcomes",
              })}
            />
            <polygon
              className="ww-hit"
              points={HITS.block}
              data-ww-hit="block"
              {...hitHandlers(api, "block", {
                readout: "Policy: Block",
                select: "outcomes",
              })}
            />
          </HairlineScene>
        );
      }}
    />
  );
}
