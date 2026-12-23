"use client";

import { Cam, proj, type BoxSpec } from "@/components/hairline/engine";
import {
  HairlineDot,
  HairlinePath,
  HairlineScene,
  HairlineSolid,
} from "@/components/hairline/primitives";
import {
  fitBoxes,
  hitPoints,
  roundedBoxSolid,
  worldPath,
} from "./geometry";
import { hitHandlers } from "./scene-hit";
import { OBSERVABILITY_DESCRIPTION, OBSERVABILITY_STEPS } from "./visual-data";
import { VisualFrame } from "./VisualFrame";

/* ------------------------------------------------------------------ */
/* Geometry                                                            */
/* ------------------------------------------------------------------ */

const C = Cam(45, 0.5, 1.66);

const REQ_PLINTH: BoxSpec = {
  x0: -8,
  y0: 42,
  x1: 20,
  y1: 66,
  z0: 0,
  z1: 6,
  r: 3.5,
  b: 1.1,
};
const REQ_TOKEN: BoxSpec = {
  x0: -1,
  y0: 48,
  x1: 13,
  y1: 60,
  z0: 6,
  z1: 19,
  r: 3,
  b: 1,
};

const LEDGER_SPINE: BoxSpec = {
  x0: 52,
  y0: 30,
  x1: 62,
  y1: 90,
  z0: 0,
  z1: 24,
  r: 3.5,
  b: 1.2,
};
const LEDGER_BODY: BoxSpec = {
  x0: 62,
  y0: 34,
  x1: 130,
  y1: 86,
  z0: 0,
  z1: 17,
  r: 5,
  b: 1.6,
};
const LEDGER_COVER: BoxSpec = {
  x0: 58,
  y0: 30,
  x1: 134,
  y1: 90,
  z0: 17,
  z1: 23,
  r: 5,
  b: 1.8,
};

const HOLD_BASE: BoxSpec = {
  x0: 20,
  y0: 108,
  x1: 58,
  y1: 142,
  z0: 0,
  z1: 4,
  r: 4,
  b: 1.2,
};
const HOLD_JAW_BACK: BoxSpec = {
  x0: 24,
  y0: 110,
  x1: 54,
  y1: 118,
  z0: 4,
  z1: 14,
  r: 3,
  b: 1.1,
};
const HOLD_BLOCK: BoxSpec = {
  x0: 28,
  y0: 118,
  x1: 50,
  y1: 134,
  z0: 4,
  z1: 26,
  r: 3.5,
  b: 1.2,
};
const HOLD_JAW_FRONT: BoxSpec = {
  x0: 24,
  y0: 134,
  x1: 54,
  y1: 142,
  z0: 4,
  z1: 14,
  r: 3,
  b: 1.1,
};

const LOGS: BoxSpec[] = [
  { x0: 130, y0: -16, x1: 176, y1: 18, z0: 0, z1: 4, r: 3, b: 1 },
  { x0: 133, y0: -13, x1: 179, y1: 21, z0: 4, z1: 8, r: 3, b: 1 },
  { x0: 136, y0: -10, x1: 182, y1: 24, z0: 8, z1: 12, r: 3, b: 1 },
];

const ANALYTICS_BASE: BoxSpec = {
  x0: 186,
  y0: 72,
  x1: 230,
  y1: 106,
  z0: 0,
  z1: 5,
  r: 4,
  b: 1.3,
};
const BARS: BoxSpec[] = [
  { x0: 190, y0: 88, x1: 198, y1: 98, z0: 5, z1: 13, r: 2, b: 0.9 },
  { x0: 199, y0: 88, x1: 207, y1: 98, z0: 5, z1: 20, r: 2, b: 0.9 },
  { x0: 208, y0: 88, x1: 216, y1: 98, z0: 5, z1: 16, r: 2, b: 0.9 },
  { x0: 217, y0: 88, x1: 225, y1: 98, z0: 5, z1: 26, r: 2, b: 0.9 },
];

fitBoxes(
  C,
  [
    REQ_PLINTH,
    REQ_TOKEN,
    LEDGER_SPINE,
    LEDGER_BODY,
    LEDGER_COVER,
    HOLD_BASE,
    HOLD_JAW_BACK,
    HOLD_BLOCK,
    HOLD_JAW_FRONT,
    ...LOGS,
    ANALYTICS_BASE,
    ...BARS,
  ],
  200,
  166,
  1.5,
);
const P = proj(C);

const SOLID = {
  reqPlinth: roundedBoxSolid(C, REQ_PLINTH),
  reqToken: roundedBoxSolid(C, REQ_TOKEN),
  spine: roundedBoxSolid(C, LEDGER_SPINE),
  body: roundedBoxSolid(C, LEDGER_BODY),
  cover: roundedBoxSolid(C, LEDGER_COVER),
  holdBase: roundedBoxSolid(C, HOLD_BASE),
  jawBack: roundedBoxSolid(C, HOLD_JAW_BACK),
  holdBlock: roundedBoxSolid(C, HOLD_BLOCK),
  jawFront: roundedBoxSolid(C, HOLD_JAW_FRONT),
  logs: LOGS.map((box) => roundedBoxSolid(C, box)),
  analyticsBase: roundedBoxSolid(C, ANALYTICS_BASE),
  bars: BARS.map((box) => roundedBoxSolid(C, box)),
};

const PATHS = {
  entry: worldPath(P, [
    [20, 54, 0],
    [36, 56, 0],
    [52, 60, 0],
  ]),
  toHold: worldPath(P, [
    [62, 88, 0],
    [52, 98, 0],
    [40, 108, 0],
  ]),
  toLogs: worldPath(P, [
    [134, 44, 0],
    [142, 30, 0],
    [150, 18, 0],
  ]),
  toAnalytics: worldPath(P, [
    [128, 88, 0],
    [156, 94, 0],
    [186, 88, 0],
  ]),
  logRows: [
    [
      [152, 0, 12],
      [170, 0, 12],
    ],
    [
      [152, 7, 12],
      [174, 7, 12],
    ],
    [
      [152, 14, 12],
      [164, 14, 12],
    ],
  ]
    .map((row) => worldPath(P, row as [number, number, number][]))
    .join(""),
};

const LEDGER_DOTS = [78, 88, 98, 108].map((x) => P(x, 64, 23));
const LOG_DOTS = [0, 7, 14].map((y) => P(146, y, 12));
const HOLD_DOT = P(39, 126, 26);
const BAR_DOT = P(221, 93, 26);

const HITS = {
  request: hitPoints(C, [REQ_PLINTH, REQ_TOKEN], 2.2),
  ledger: hitPoints(C, [LEDGER_SPINE, LEDGER_BODY, LEDGER_COVER], 2),
  holds: hitPoints(C, [HOLD_BASE, HOLD_JAW_BACK, HOLD_BLOCK, HOLD_JAW_FRONT], 2),
  logs: hitPoints(C, LOGS, 2),
  analytics: hitPoints(C, [ANALYTICS_BASE, ...BARS], 2),
};

/* ------------------------------------------------------------------ */
/* Presentation                                                        */
/* ------------------------------------------------------------------ */

export function ObservabilityFlowVisual() {
  return (
    <VisualFrame
      title="Observe"
      description={OBSERVABILITY_DESCRIPTION}
      steps={OBSERVABILITY_STEPS}
      renderScene={(api) => {
        const active = api.active;
        const request = active === "request";
        const ledger = active === "ledger";
        const holds = active === "holds";
        const logs = active === "logs";
        const analytics = active === "analytics";

        return (
          <HairlineScene theme="paper" className="ww-scene">
            {/* ground guides */}
            <HairlinePath
              d={PATHS.entry}
              className="ww-guide"
              dashed
              tone="mid"
              active={request || ledger}
            />
            <HairlinePath
              d={PATHS.toHold}
              className="ww-guide"
              dashed
              tone="mid"
              active={ledger || holds}
              data-ww-path="holds"
            />
            <HairlinePath
              d={PATHS.toLogs}
              className="ww-guide"
              dashed
              tone="mid"
              active={ledger || logs}
              data-ww-path="logs"
            />
            <HairlinePath
              d={PATHS.toAnalytics}
              className="ww-guide"
              dashed
              tone="mid"
              active={ledger || analytics}
              data-ww-path="analytics"
            />

            {/* request token feeding the ledger */}
            <HairlineSolid
              {...SOLID.reqPlinth}
              active={request}
              raised
              data-ww-solid="request"
            />
            <HairlineSolid
              {...SOLID.reqToken}
              active={request}
              raised
              data-ww-solid="request"
            />

            {/* canonical ledger: spine, body, cover slab, entry dots */}
            <HairlineSolid
              {...SOLID.spine}
              active={ledger}
              raised
              data-ww-solid="ledger"
            />
            <HairlineSolid
              {...SOLID.body}
              active={ledger}
              raised
              data-ww-solid="ledger"
            />
            <HairlineSolid
              {...SOLID.cover}
              active={ledger}
              raised
              data-ww-solid="ledger"
            />
            {LEDGER_DOTS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.6}
                camera={C}
                variant={ledger ? (i === 1 ? "dot" : "m") : "m"}
              />
            ))}

            {/* request logs: three thin fanned sheets with row marks */}
            {SOLID.logs.map((sheet, i) => (
              <HairlineSolid
                key={i}
                {...sheet}
                active={logs}
                raised
                data-ww-solid="logs"
              />
            ))}
            <HairlinePath d={PATHS.logRows} tone="lo" />
            {LOG_DOTS.map((dot, i) => (
              <HairlineDot
                key={i}
                cx={dot[0]}
                cy={dot[1]}
                r={1.4}
                camera={C}
                variant={logs && i === 0 ? "dot" : "m"}
              />
            ))}

            {/* durable budget_holds clamp */}
            <HairlineSolid
              {...SOLID.holdBase}
              active={holds}
              raised
              data-ww-solid="holds"
            />
            <HairlineSolid
              {...SOLID.jawBack}
              active={holds}
              raised
              data-ww-solid="holds"
            />
            <HairlineSolid
              {...SOLID.holdBlock}
              active={holds}
              raised
              data-ww-solid="holds"
            />
            <HairlineSolid
              {...SOLID.jawFront}
              active={holds}
              raised
              data-ww-solid="holds"
            />
            <HairlineDot
              cx={HOLD_DOT[0]}
              cy={HOLD_DOT[1]}
              r={1.8}
              camera={C}
              tone="amber"
            />

            {/* analytics: plinth with four rounded bars */}
            <HairlineSolid
              {...SOLID.analyticsBase}
              active={analytics}
              raised
              data-ww-solid="analytics"
            />
            {SOLID.bars.map((bar, i) => (
              <HairlineSolid
                key={i}
                {...bar}
                active={analytics}
                raised
                data-ww-solid="analytics"
              />
            ))}
            <HairlineDot
              cx={BAR_DOT[0]}
              cy={BAR_DOT[1]}
              r={1.8}
              camera={C}
              tone="mint"
            />

            {/* static rest-pose hit targets */}
            <path
              className="ww-hit-line"
              d={PATHS.toHold}
              data-ww-hit="holds"
              {...hitHandlers(api, "holds")}
            />
            <path
              className="ww-hit-line"
              d={PATHS.toLogs}
              data-ww-hit="logs"
              {...hitHandlers(api, "logs")}
            />
            <path
              className="ww-hit-line"
              d={PATHS.toAnalytics}
              data-ww-hit="analytics"
              {...hitHandlers(api, "analytics")}
            />
            <polygon
              className="ww-hit"
              points={HITS.request}
              data-ww-hit="request"
              {...hitHandlers(api, "request")}
            />
            <polygon
              className="ww-hit"
              points={HITS.ledger}
              data-ww-hit="ledger"
              {...hitHandlers(api, "ledger")}
            />
            <polygon
              className="ww-hit"
              points={HITS.holds}
              data-ww-hit="holds"
              {...hitHandlers(api, "holds")}
            />
            <polygon
              className="ww-hit"
              points={HITS.logs}
              data-ww-hit="logs"
              {...hitHandlers(api, "logs")}
            />
            <polygon
              className="ww-hit"
              points={HITS.analytics}
              data-ww-hit="analytics"
              {...hitHandlers(api, "analytics")}
            />
          </HairlineScene>
        );
      }}
    />
  );
}
