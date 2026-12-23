"use client";

import type { PointerEvent } from "react";
import { Cam, proj } from "@/components/hairline/engine";
import {
  HairlineDot,
  HairlinePath,
  HairlineScene,
  HairlineSolid,
} from "@/components/hairline/primitives";
import {
  boxAtScreen,
  boxCentre,
  cylinderSolid,
  designPath,
  fitDesign,
  hitPoints,
  roundedBoxSolid,
  worldAtScreen,
} from "./guide-geometry";
import { GUIDE_BY_ID } from "./guide-data";
import { GuideIllustration, type GuideSceneApi } from "./GuideIllustration";

/* ------------------------------------------------------------------ */
/* Geometry (400 x 320 viewBox, Cam(45, 0.5, S))                       */
/* ------------------------------------------------------------------ */

const GUIDE = GUIDE_BY_ID["guide-governance"];
const C = Cam(45, 0.5, 1.2);

// Entry: request token on a plinth.
const REQ_PLINTH = boxAtScreen(-148, 40, 34, 32, 0, 8, 4.5, 1.3);
const REQ_TOKEN = boxAtScreen(-148, 40, 20, 20, 8, 23, 3.2, 1.0);

// Budget hold: base pad, coin stack, back post + pressing jaw clamp.
const BUDGET_BASE = boxAtScreen(-86, 44, 38, 34, 0, 6, 4.5, 1.3);
const BUDGET_POST = boxAtScreen(-86, 28, 10, 10, 0, 30, 2.5, 0.9);
const BUDGET_JAW = boxAtScreen(-86, 40, 34, 14, 20, 26, 3.2, 1.0);
const COIN_ZS = [6, 10.6, 15.3, 20] as const;
const COIN_R = 10.5;

// Pre-check gate: sill, two posts, lintel, 5 evaluator pins, 10 beads.
const GATE_SILL = {
  x0: -10,
  y0: -36,
  x1: 10,
  y1: 36,
  z0: 0,
  z1: 3.2,
  r: 1.6,
  b: 0.8,
};
const GATE_POST_A = {
  x0: -7,
  y0: -32,
  x1: 7,
  y1: -18,
  z0: 0,
  z1: 50,
  r: 4,
  b: 1.3,
};
const GATE_POST_B = {
  x0: -7,
  y0: 18,
  x1: 7,
  y1: 32,
  z0: 0,
  z1: 50,
  r: 4,
  b: 1.3,
};
const GATE_LINTEL = {
  x0: -11,
  y0: -36,
  x1: 11,
  y1: 36,
  z0: 50,
  z1: 62,
  r: 5.5,
  b: 1.8,
};

// Post-check checkpoint on a dais above the outcomes.
const CHECK_DAIS = boxAtScreen(102, -56, 30, 28, 0, 5, 4, 1.2);
const CHECK_POST = boxAtScreen(102, -56, 15, 15, 5, 34, 3.6, 1.2);
const CHECK_CAP = boxAtScreen(102, -56, 21, 21, 34, 39, 3.4, 1.1);

// Outcome trays: distinct silhouettes per outcome, not colour alone.
const ALLOW_TRAY = boxAtScreen(106, -8, 30, 30, 0, 6, 4.2, 1.3);
const ALLOW_TOKEN = boxAtScreen(106, -8, 16, 16, 6, 17, 3, 1.0);
const WARN_TRAY = boxAtScreen(134, 50, 30, 30, 0, 6, 4.2, 1.3);
const WARN_FIN = boxAtScreen(134, 50, 10, 10, 6, 27, 2.8, 0.9);
const BLOCK_TRAY = boxAtScreen(88, 104, 30, 30, 0, 6, 4.2, 1.3);
const BLOCK_BAR = boxAtScreen(88, 104, 30, 10, 6, 25, 2.6, 0.9);

fitDesign(
  C,
  [
    REQ_PLINTH,
    REQ_TOKEN,
    BUDGET_BASE,
    BUDGET_POST,
    BUDGET_JAW,
    GATE_SILL,
    GATE_POST_A,
    GATE_POST_B,
    GATE_LINTEL,
    CHECK_DAIS,
    CHECK_POST,
    CHECK_CAP,
    ALLOW_TRAY,
    ALLOW_TOKEN,
    WARN_TRAY,
    WARN_FIN,
    BLOCK_TRAY,
    BLOCK_BAR,
  ],
  200,
  172,
  340,
  240,
);
const P = proj(C);

const SOLID = {
  reqPlinth: roundedBoxSolid(C, REQ_PLINTH),
  reqToken: roundedBoxSolid(C, REQ_TOKEN),
  budgetBase: roundedBoxSolid(C, BUDGET_BASE),
  budgetPost: roundedBoxSolid(C, BUDGET_POST),
  budgetJaw: roundedBoxSolid(C, BUDGET_JAW),
  coins: [0, 1, 2].map((i) => {
    const [cx, cy] = boxCentre(BUDGET_BASE);
    return cylinderSolid(C, cx, cy, COIN_R, COIN_ZS[i], COIN_ZS[i + 1], 28);
  }),
  gateSill: roundedBoxSolid(C, GATE_SILL),
  gatePostA: roundedBoxSolid(C, GATE_POST_A),
  gatePostB: roundedBoxSolid(C, GATE_POST_B),
  gateLintel: roundedBoxSolid(C, GATE_LINTEL),
  checkDais: roundedBoxSolid(C, CHECK_DAIS),
  checkPost: roundedBoxSolid(C, CHECK_POST),
  checkCap: roundedBoxSolid(C, CHECK_CAP),
  allowTray: roundedBoxSolid(C, ALLOW_TRAY),
  allowToken: roundedBoxSolid(C, ALLOW_TOKEN),
  warnTray: roundedBoxSolid(C, WARN_TRAY),
  warnFin: roundedBoxSolid(C, WARN_FIN),
  blockTray: roundedBoxSolid(C, BLOCK_TRAY),
  blockBar: roundedBoxSolid(C, BLOCK_BAR),
};

const CENTRES = {
  request: boxCentre(REQ_TOKEN),
  budget: boxCentre(BUDGET_BASE),
  budgetJaw: boxCentre(BUDGET_JAW),
  check: boxCentre(CHECK_CAP),
  allow: boxCentre(ALLOW_TOKEN),
  warn: boxCentre(WARN_FIN),
  block: boxCentre(BLOCK_BAR),
};

const DOTS = {
  request: P(CENTRES.request[0], CENTRES.request[1], REQ_TOKEN.z1),
  budget: P(CENTRES.budgetJaw[0], CENTRES.budgetJaw[1], BUDGET_JAW.z1),
  check: P(CENTRES.check[0], CENTRES.check[1], CHECK_CAP.z1),
  allow: P(CENTRES.allow[0], CENTRES.allow[1], ALLOW_TOKEN.z1),
  warn: P(CENTRES.warn[0], CENTRES.warn[1], WARN_FIN.z1),
  block: P(CENTRES.block[0], CENTRES.block[1], BLOCK_BAR.z1),
};

// 5 evaluator pins across the sill threshold inside the gate opening;
// 10 category beads in a row along the lintel top.
const EVALUATOR_PINS = [-12, -6, 0, 6, 12].map((y) =>
  P(0, y, GATE_SILL.z1),
);
const CATEGORY_BEADS = Array.from({ length: 10 }, (_, i) => {
  const [ox, oy] = worldAtScreen(-24 + (i * 48) / 9, 0);
  return P(ox, oy, GATE_LINTEL.z1);
});

const GUIDES = {
  entry1: designPath(P, [
    [-126, 40],
    [-113, 42],
  ]),
  entry2: designPath(P, [
    [-60, 42],
    [-48, 32],
    [-32, 12],
  ]),
  returnTrack: designPath(P, [
    [32, -12],
    [56, -38],
    [84, -52],
  ]),
  allow: designPath(P, [
    [34, 2],
    [58, -4],
    [88, -8],
  ]),
  warn: designPath(P, [
    [34, 2],
    [64, 26],
    [104, 44],
    [113, 50],
  ]),
  block: designPath(P, [
    [34, 2],
    [52, 38],
    [64, 86],
    [70, 104],
  ]),
};

const HITS = {
  request: hitPoints(C, [REQ_PLINTH, REQ_TOKEN], 2),
  budget: hitPoints(C, [BUDGET_BASE, BUDGET_POST, BUDGET_JAW], 2),
  gate: hitPoints(C, [GATE_SILL, GATE_POST_A, GATE_POST_B, GATE_LINTEL], 2),
  postcheck: hitPoints(C, [CHECK_DAIS, CHECK_POST, CHECK_CAP], 2),
  allow: hitPoints(C, [ALLOW_TRAY, ALLOW_TOKEN], 2),
  warn: hitPoints(C, [WARN_TRAY, WARN_FIN], 2),
  block: hitPoints(C, [BLOCK_TRAY, BLOCK_BAR], 2),
};

function partHandlers(api: GuideSceneApi, part: string) {
  return {
    onPointerEnter: (event: PointerEvent<SVGElement>) => {
      if (event.pointerType !== "touch") api.hover(part);
    },
    onPointerLeave: () => api.unhover(part),
  };
}

/* ------------------------------------------------------------------ */
/* Presentation                                                        */
/* ------------------------------------------------------------------ */

export function GuardrailIllustration() {
  return (
    <GuideIllustration guide={GUIDE}>
      {(api) => {
        const highlight = api.active ?? "gate";
        const isRequest = highlight === "request";
        const isBudget = highlight === "budget";
        const isGate = highlight === "gate";
        const isPostcheck = highlight === "postcheck";
        const isAllow = highlight === "allow";
        const isWarn = highlight === "warn";
        const isBlock = highlight === "block";

        return (
          <HairlineScene theme="warm" className="gi-scene">
            {/* ground guides */}
            <HairlinePath
              d={GUIDES.entry1}
              className="gi-guide"
              dashed
              tone="mid"
              active={isRequest || isBudget}
            />
            <HairlinePath
              d={GUIDES.entry2}
              className="gi-guide"
              dashed
              tone="mid"
              active={isBudget}
            />
            <HairlinePath
              d={GUIDES.returnTrack}
              className="gi-guide"
              dashed
              tone="mid"
              active={isPostcheck}
            />
            <HairlinePath
              d={GUIDES.allow}
              className="gi-guide"
              dashed
              tone="mid"
              active={isAllow}
              data-guide-path="allow"
            />
            <HairlinePath
              d={GUIDES.warn}
              className="gi-guide"
              dashed
              tone="mid"
              active={isWarn}
              data-guide-path="warn"
            />
            <HairlinePath
              d={GUIDES.block}
              className="gi-guide"
              dashed
              tone="coral"
              active={isBlock}
              data-guide-path="block"
            />

            {/* request token + plinth */}
            <HairlineSolid
              {...SOLID.reqPlinth}
              active={isRequest}
              raised
              data-guide-solid="request"
            />
            <HairlineSolid
              {...SOLID.reqToken}
              active={isRequest}
              raised
              data-guide-solid="request"
            />
            <HairlineDot
              cx={DOTS.request[0]}
              cy={DOTS.request[1]}
              r={2.2}
              camera={C}
              variant={isRequest ? "dot" : "m"}
            />

            {/* budget hold: clamped coin stack */}
            <HairlineSolid
              {...SOLID.budgetPost}
              active={isBudget}
              raised
              data-guide-solid="budget"
            />
            <HairlineSolid
              {...SOLID.budgetBase}
              active={isBudget}
              raised
              data-guide-solid="budget"
            />
            {SOLID.coins.map((coin, i) => (
              <HairlineSolid
                key={i}
                {...coin}
                active={isBudget}
                raised
                data-guide-solid="budget"
              />
            ))}
            <HairlineSolid
              {...SOLID.budgetJaw}
              active={isBudget}
              raised
              data-guide-solid="budget"
            />
            <HairlineDot
              cx={DOTS.budget[0]}
              cy={DOTS.budget[1]}
              r={2.4}
              camera={C}
              tone="amber"
            />

            {/* pre-check policy gate: sill, evaluator pins, posts, lintel, category beads */}
            <HairlineSolid
              {...SOLID.gateSill}
              active={isGate}
              raised
              data-guide-solid="gate"
            />
            {EVALUATOR_PINS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.6}
                camera={C}
                variant={isGate ? (i === 2 ? "dot" : "m") : "off"}
              />
            ))}
            <HairlineSolid
              {...SOLID.gatePostA}
              active={isGate}
              raised
              data-guide-solid="gate"
            />
            <HairlineSolid
              {...SOLID.gatePostB}
              active={isGate}
              raised
              data-guide-solid="gate"
            />
            <HairlineSolid
              {...SOLID.gateLintel}
              active={isGate}
              raised
              data-guide-solid="gate"
            />
            {CATEGORY_BEADS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.2}
                camera={C}
                variant={isGate ? "m" : "off"}
              />
            ))}

            {/* post-check checkpoint */}
            <HairlineSolid
              {...SOLID.checkDais}
              active={isPostcheck}
              raised
              data-guide-solid="postcheck"
            />
            <HairlineSolid
              {...SOLID.checkPost}
              active={isPostcheck}
              raised
              data-guide-solid="postcheck"
            />
            <HairlineSolid
              {...SOLID.checkCap}
              active={isPostcheck}
              raised
              data-guide-solid="postcheck"
            />
            <HairlineDot
              cx={DOTS.check[0]}
              cy={DOTS.check[1]}
              r={2.2}
              camera={C}
              variant={isPostcheck ? "dot" : "m"}
            />

            {/* outcome trays */}
            <HairlineSolid
              {...SOLID.allowTray}
              active={isAllow}
              raised
              data-guide-solid="allow"
            />
            <HairlineSolid
              {...SOLID.allowToken}
              active={isAllow}
              raised
              data-guide-solid="allow"
            />
            <HairlineDot
              cx={DOTS.allow[0]}
              cy={DOTS.allow[1]}
              r={2.6}
              camera={C}
              tone="mint"
            />

            <HairlineSolid
              {...SOLID.warnTray}
              active={isWarn}
              raised
              data-guide-solid="warn"
            />
            <HairlineSolid
              {...SOLID.warnFin}
              active={isWarn}
              raised
              data-guide-solid="warn"
            />
            <HairlineDot
              cx={DOTS.warn[0]}
              cy={DOTS.warn[1]}
              r={2.6}
              camera={C}
              tone="amber"
            />

            <HairlineSolid
              {...SOLID.blockTray}
              active={isBlock}
              raised
              data-guide-solid="block"
            />
            <HairlineSolid
              {...SOLID.blockBar}
              active={isBlock}
              raised
              data-guide-solid="block"
            />
            <HairlineDot
              cx={DOTS.block[0]}
              cy={DOTS.block[1]}
              r={2.6}
              camera={C}
              tone="coral"
            />

            {/* static rest-pose hit targets (Hairline rule 01) */}
            <polygon
              className="gi-hit"
              points={HITS.request}
              data-guide-hit="request"
              {...partHandlers(api, "request")}
            />
            <polygon
              className="gi-hit"
              points={HITS.budget}
              data-guide-hit="budget"
              {...partHandlers(api, "budget")}
            />
            <polygon
              className="gi-hit"
              points={HITS.gate}
              data-guide-hit="gate"
              {...partHandlers(api, "gate")}
            />
            <polygon
              className="gi-hit"
              points={HITS.postcheck}
              data-guide-hit="postcheck"
              {...partHandlers(api, "postcheck")}
            />
            <polygon
              className="gi-hit"
              points={HITS.allow}
              data-guide-hit="allow"
              {...partHandlers(api, "allow")}
            />
            <polygon
              className="gi-hit"
              points={HITS.warn}
              data-guide-hit="warn"
              {...partHandlers(api, "warn")}
            />
            <polygon
              className="gi-hit"
              points={HITS.block}
              data-guide-hit="block"
              {...partHandlers(api, "block")}
            />
          </HairlineScene>
        );
      }}
    </GuideIllustration>
  );
}
