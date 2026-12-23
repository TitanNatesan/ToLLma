"use client";

import type { PointerEvent } from "react";
import { Cam, proj, type BoxSpec } from "@/components/hairline/engine";
import {
  HairlineDot,
  HairlinePath,
  HairlineScene,
  HairlineSolid,
} from "@/components/hairline/primitives";
import {
  boxAtScreen,
  boxCentre,
  designPath,
  fitDesign,
  hitPoints,
  ringPath,
  roundedBoxSolid,
  worldAtScreen,
} from "./guide-geometry";
import { GUIDE_BY_ID } from "./guide-data";
import { GuideIllustration, type GuideSceneApi } from "./GuideIllustration";

/* ------------------------------------------------------------------ */
/* Geometry (400 x 320 viewBox, Cam(45, 0.5, S))                       */
/* ------------------------------------------------------------------ */

const GUIDE = GUIDE_BY_ID["guide-observability"];
const C = Cam(45, 0.5, 1.2);

// Request token at upper left.
const REQ_PLINTH = boxAtScreen(-132, -64, 32, 32, 0, 7, 4.2, 1.2);
const REQ_TOKEN = boxAtScreen(-132, -64, 20, 20, 7, 22, 3.2, 1.0);

// Stacked usage ledger at center: three offset volumes with entry dots.
const LEDGER_LOWER = boxAtScreen(-20, -4, 54, 42, 0, 12, 5, 1.6);
const LEDGER_MIDDLE = boxAtScreen(-15, -7, 48, 36, 12, 21, 4.5, 1.4);
const LEDGER_TOP = boxAtScreen(-10, -9, 42, 30, 21, 29, 4.5, 1.4);

// Budget holds: clamped slips on a base pad (distinct from What We Do).
const HOLD_BASE = boxAtScreen(-108, 72, 38, 34, 0, 5, 4.2, 1.3);
const HOLD_SLIP_A = boxAtScreen(-108, 72, 28, 22, 5, 8.5, 2.2, 0.8);
const HOLD_SLIP_B = boxAtScreen(-106, 71, 24, 18, 8.5, 11.8, 2.2, 0.8);
const HOLD_CLIP = boxAtScreen(-108, 72, 26, 9, 11.8, 17.5, 2.6, 0.9);
const HOLD_KNOB = boxAtScreen(-108, 72, 9, 9, 17.5, 22.5, 2.2, 0.8);

// Request logs: three upright files on a shelf at upper right.
const LOG_SHELF = boxAtScreen(104, -62, 54, 34, 0, 6, 4.5, 1.3);
const LOG_SHELF_CENTRE = boxCentre(LOG_SHELF);

function boxAtWorld(
  cx: number,
  cy: number,
  w: number,
  d: number,
  z0: number,
  z1: number,
  r = 2,
  b = 0.8,
): BoxSpec {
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

const LOG_TOPS = [30, 35, 28] as const;
const LOG_OFFSETS = [-21, 0, 21] as const;
const LOG_FILES = LOG_OFFSETS.map((dx, i) => {
  const [ox, oy] = worldAtScreen(dx, 0);
  return boxAtWorld(
    LOG_SHELF_CENTRE[0] + ox,
    LOG_SHELF_CENTRE[1] + oy,
    18,
    6,
    6,
    LOG_TOPS[i],
    2.2,
    0.8,
  );
});

// Analytics: chart bars on a plinth read under a ring lens on a slim post.
const ANALYTICS_BASE = boxAtScreen(96, 78, 46, 40, 0, 5, 4.5, 1.3);
const BAR_0 = boxAtScreen(82, 74, 8, 8, 5, 13, 2, 0.8);
const BAR_1 = boxAtScreen(96, 74, 8, 8, 5, 19, 2, 0.8);
const BAR_2 = boxAtScreen(110, 74, 8, 8, 5, 15, 2, 0.8);
const ANALYTICS_POST = boxAtScreen(112, 78, 7, 7, 5, 22, 2.2, 0.8);

fitDesign(
  C,
  [
    REQ_PLINTH,
    REQ_TOKEN,
    LEDGER_LOWER,
    LEDGER_MIDDLE,
    LEDGER_TOP,
    HOLD_BASE,
    HOLD_SLIP_A,
    HOLD_SLIP_B,
    HOLD_CLIP,
    HOLD_KNOB,
    LOG_SHELF,
    ...LOG_FILES,
    ANALYTICS_BASE,
    BAR_0,
    BAR_1,
    BAR_2,
    ANALYTICS_POST,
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
  ledgerLower: roundedBoxSolid(C, LEDGER_LOWER),
  ledgerMiddle: roundedBoxSolid(C, LEDGER_MIDDLE),
  ledgerTop: roundedBoxSolid(C, LEDGER_TOP),
  holdBase: roundedBoxSolid(C, HOLD_BASE),
  holdSlipA: roundedBoxSolid(C, HOLD_SLIP_A),
  holdSlipB: roundedBoxSolid(C, HOLD_SLIP_B),
  holdClip: roundedBoxSolid(C, HOLD_CLIP),
  holdKnob: roundedBoxSolid(C, HOLD_KNOB),
  logShelf: roundedBoxSolid(C, LOG_SHELF),
  logFiles: LOG_FILES.map((box) => roundedBoxSolid(C, box)),
  analyticsBase: roundedBoxSolid(C, ANALYTICS_BASE),
  bars: [BAR_0, BAR_1, BAR_2].map((box) => roundedBoxSolid(C, box)),
  analyticsPost: roundedBoxSolid(C, ANALYTICS_POST),
};

const CENTRES = {
  request: boxCentre(REQ_TOKEN),
  ledgerTop: boxCentre(LEDGER_TOP),
  holdKnob: boxCentre(HOLD_KNOB),
  analytics: boxCentre(ANALYTICS_BASE),
};

const REQ_DOT = P(CENTRES.request[0], CENTRES.request[1], REQ_TOKEN.z1);
const HOLD_DOT = P(CENTRES.holdKnob[0], CENTRES.holdKnob[1], HOLD_KNOB.z1);
const LEDGER_DOTS = [-12, -4, 4, 12].map((t) => {
  const [ox, oy] = worldAtScreen(t, 0);
  return P(
    CENTRES.ledgerTop[0] + ox,
    CENTRES.ledgerTop[1] + oy,
    LEDGER_TOP.z1,
  );
});
const LOG_DOTS = LOG_FILES.map((box, i) => {
  const [cx, cy] = boxCentre(box);
  return P(cx, cy, LOG_TOPS[i]);
});
const ANALYTICS_RING = ringPath(
  P,
  CENTRES.analytics[0],
  CENTRES.analytics[1],
  16,
  22,
  40,
);
const ANALYTICS_DOT = P(CENTRES.analytics[0], CENTRES.analytics[1], 22);

const GUIDES = {
  requestLedger: designPath(P, [
    [-108, -58],
    [-82, -44],
    [-52, -22],
  ]),
  ledgerHolds: designPath(P, [
    [-36, 8],
    [-66, 34],
    [-100, 58],
  ]),
  ledgerLogs: designPath(P, [
    [10, -28],
    [42, -50],
    [76, -62],
  ]),
  ledgerAnalytics: designPath(P, [
    [12, 4],
    [44, 46],
    [68, 74],
  ]),
  logsAnalytics: designPath(P, [
    [100, -44],
    [116, -8],
    [104, 48],
    [102, 64],
  ]),
};

const HITS = {
  request: hitPoints(C, [REQ_PLINTH, REQ_TOKEN], 2),
  ledger: hitPoints(C, [LEDGER_LOWER, LEDGER_MIDDLE, LEDGER_TOP], 2),
  holds: hitPoints(
    C,
    [HOLD_BASE, HOLD_SLIP_A, HOLD_SLIP_B, HOLD_CLIP, HOLD_KNOB],
    2,
  ),
  logs: hitPoints(C, [LOG_SHELF, ...LOG_FILES], 2),
  analytics: hitPoints(
    C,
    [ANALYTICS_BASE, BAR_0, BAR_1, BAR_2, ANALYTICS_POST],
    2,
  ),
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

export function AuditTrailIllustration() {
  return (
    <GuideIllustration guide={GUIDE}>
      {(api) => {
        const highlight = api.active ?? "ledger";
        const isRequest = highlight === "request";
        const isLedger = highlight === "ledger";
        const isHolds = highlight === "holds";
        const isLogs = highlight === "logs";
        const isAnalytics = highlight === "analytics";

        return (
          <HairlineScene theme="neutral" className="gi-scene">
            {/* dashed provenance guides */}
            <HairlinePath
              d={GUIDES.requestLedger}
              className="gi-guide"
              dashed
              tone="mid"
              active={isRequest}
            />
            <HairlinePath
              d={GUIDES.ledgerHolds}
              className="gi-guide"
              dashed
              tone="mid"
              active={isHolds}
              data-guide-path="holds"
            />
            <HairlinePath
              d={GUIDES.ledgerLogs}
              className="gi-guide"
              dashed
              tone="mid"
              active={isLogs}
              data-guide-path="logs"
            />
            <HairlinePath
              d={GUIDES.ledgerAnalytics}
              className="gi-guide"
              dashed
              tone="mid"
              active={isAnalytics}
              data-guide-path="analytics"
            />
            <HairlinePath
              d={GUIDES.logsAnalytics}
              className="gi-guide"
              dashed
              tone="mid"
              active={isAnalytics}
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
              cx={REQ_DOT[0]}
              cy={REQ_DOT[1]}
              r={2.2}
              camera={C}
              variant={isRequest ? "dot" : "m"}
            />

            {/* stacked usage ledger with entry dots */}
            <HairlineSolid
              {...SOLID.ledgerLower}
              active={isLedger}
              raised
              data-guide-solid="ledger"
            />
            <HairlineSolid
              {...SOLID.ledgerMiddle}
              active={isLedger}
              raised
              data-guide-solid="ledger"
            />
            <HairlineSolid
              {...SOLID.ledgerTop}
              active={isLedger}
              raised
              data-guide-solid="ledger"
            />
            {LEDGER_DOTS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.8}
                camera={C}
                variant={isLedger ? (i === 1 ? "dot" : "m") : "m"}
              />
            ))}

            {/* budget holds: clamped slips with amber marker */}
            <HairlineSolid
              {...SOLID.holdBase}
              active={isHolds}
              raised
              data-guide-solid="holds"
            />
            <HairlineSolid
              {...SOLID.holdSlipA}
              active={isHolds}
              raised
              data-guide-solid="holds"
            />
            <HairlineSolid
              {...SOLID.holdSlipB}
              active={isHolds}
              raised
              data-guide-solid="holds"
            />
            <HairlineSolid
              {...SOLID.holdClip}
              active={isHolds}
              raised
              data-guide-solid="holds"
            />
            <HairlineSolid
              {...SOLID.holdKnob}
              active={isHolds}
              raised
              data-guide-solid="holds"
            />
            <HairlineDot
              cx={HOLD_DOT[0]}
              cy={HOLD_DOT[1]}
              r={2.4}
              camera={C}
              tone="amber"
            />

            {/* request logs: shelf with three upright files */}
            <HairlineSolid
              {...SOLID.logShelf}
              active={isLogs}
              raised
              data-guide-solid="logs"
            />
            {SOLID.logFiles.map((file, i) => (
              <HairlineSolid
                key={i}
                {...file}
                active={isLogs}
                raised
                data-guide-solid="logs"
              />
            ))}
            {LOG_DOTS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.5}
                camera={C}
                variant={isLogs ? (i === 1 ? "dot" : "m") : "m"}
              />
            ))}

            {/* analytics: chart plinth with scanning ring lens + mint mark */}
            <HairlineSolid
              {...SOLID.analyticsBase}
              active={isAnalytics}
              raised
              data-guide-solid="analytics"
            />
            <HairlineSolid
              {...SOLID.analyticsPost}
              active={isAnalytics}
              raised
              data-guide-solid="analytics"
            />
            {SOLID.bars.map((bar, i) => (
              <HairlineSolid
                key={i}
                {...bar}
                active={isAnalytics}
                raised
                data-guide-solid="analytics"
              />
            ))}
            <HairlinePath
              d={ANALYTICS_RING}
              tone="mid"
              active={isAnalytics}
              data-guide-lens
            />
            <HairlineDot
              cx={ANALYTICS_DOT[0]}
              cy={ANALYTICS_DOT[1]}
              r={2.6}
              camera={C}
              tone="mint"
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
              points={HITS.ledger}
              data-guide-hit="ledger"
              {...partHandlers(api, "ledger")}
            />
            <polygon
              className="gi-hit"
              points={HITS.holds}
              data-guide-hit="holds"
              {...partHandlers(api, "holds")}
            />
            <polygon
              className="gi-hit"
              points={HITS.logs}
              data-guide-hit="logs"
              {...partHandlers(api, "logs")}
            />
            <polygon
              className="gi-hit"
              points={HITS.analytics}
              data-guide-hit="analytics"
              {...partHandlers(api, "analytics")}
            />
          </HairlineScene>
        );
      }}
    </GuideIllustration>
  );
}
