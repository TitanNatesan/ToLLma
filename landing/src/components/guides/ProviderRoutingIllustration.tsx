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

const GUIDE = GUIDE_BY_ID["guide-routing"];
const C = Cam(45, 0.5, 1.2);

const REQ_PLINTH = boxAtScreen(-112, 34, 36, 36, 0, 8, 4.5, 1.3);
const REQ_TOKEN = boxAtScreen(-112, 34, 22, 22, 8, 24, 3.2, 1.0);

const HUB_BASE = boxAtScreen(0, 0, 62, 62, 0, 9, 6, 1.8);
const HUB_SHAFT = boxAtScreen(0, 0, 44, 44, 9, 70, 6, 1.8);
const HUB_CAP = boxAtScreen(0, 0, 52, 52, 70, 80, 6, 1.8);

const PAD_COLS = [92, 154] as const;
const PAD_ROWS = [-46, 26, 98] as const;
const PAD_SIZE = 30;
const PROVIDER_KEYS = [
  "openai",
  "anthropic",
  "gemini",
  "vertex",
  "bedrock",
  "custom",
] as const;

/** Dot codes 1-6 in screen-plane offsets on each pad's top face. */
const PIP_PATTERNS: readonly (readonly [number, number][])[] = [
  [[0, 0]],
  [
    [-5.5, 0],
    [5.5, 0],
  ],
  [
    [0, -4.5],
    [-6, 4.5],
    [6, 4.5],
  ],
  [
    [-5.5, -3.5],
    [5.5, -3.5],
    [-5.5, 3.5],
    [5.5, 3.5],
  ],
  [
    [-6, -4],
    [6, -4],
    [-6, 4],
    [6, 4],
    [0, 0],
  ],
  [
    [-7, -3.5],
    [0, -3.5],
    [7, -3.5],
    [-7, 3.5],
    [0, 3.5],
    [7, 3.5],
  ],
];

const RAW_PADS = PROVIDER_KEYS.map((key, index) => {
  const col = index % 2;
  const row = Math.floor(index / 2);
  return {
    key,
    col,
    row,
    box: boxAtScreen(PAD_COLS[col], PAD_ROWS[row], PAD_SIZE, PAD_SIZE, 0, 8, 4, 1.2),
  };
});

fitDesign(
  C,
  [REQ_PLINTH, REQ_TOKEN, HUB_BASE, HUB_SHAFT, HUB_CAP, ...RAW_PADS.map((p) => p.box)],
  200,
  172,
  340,
  240,
);
const P = proj(C);

function padDots(box: BoxSpec, pattern: readonly (readonly [number, number])[]) {
  const [cx, cy] = boxCentre(box);
  return pattern.map(([dx, dy]) => {
    const [ox, oy] = worldAtScreen(dx, dy);
    return P(cx + ox, cy + oy, box.z1) as [number, number];
  });
}

const PADS = RAW_PADS.map((pad, index) => ({
  ...pad,
  solid: roundedBoxSolid(C, pad.box),
  dots: padDots(pad.box, PIP_PATTERNS[index]),
}));

const SOLID = {
  requestPlinth: roundedBoxSolid(C, REQ_PLINTH),
  requestToken: roundedBoxSolid(C, REQ_TOKEN),
  hubBase: roundedBoxSolid(C, HUB_BASE),
  hubShaft: roundedBoxSolid(C, HUB_SHAFT),
  hubCap: roundedBoxSolid(C, HUB_CAP),
};

const HUB_CENTRE = boxCentre(HUB_CAP);
const HUB_RING = ringPath(P, HUB_CENTRE[0], HUB_CENTRE[1], 12, HUB_CAP.z1, 36);
const HUB_DOT = P(HUB_CENTRE[0], HUB_CENTRE[1], HUB_CAP.z1);
const REQ_CENTRE = boxCentre(REQ_TOKEN);
const REQ_DOT = P(REQ_CENTRE[0], REQ_CENTRE[1], REQ_TOKEN.z1);

const GUIDES = {
  entry: designPath(P, [
    [-86.5, 34],
    [-64, 22],
    [-42, 2],
  ]),
  trunk: designPath(P, [
    [44, 0],
    [62, 0],
  ]),
  spine: designPath(P, [
    [62, -46],
    [62, 98],
  ]),
  bridge: designPath(P, [
    [62, -10],
    [123, -10],
  ]),
  subSpine: designPath(P, [
    [123, -46],
    [123, 98],
  ]),
  branches: PADS.map((pad) => {
    const dy = PAD_ROWS[pad.row];
    return pad.col === 0
      ? designPath(P, [
          [62, dy],
          [71, dy],
        ])
      : designPath(P, [
          [123, dy],
          [133, dy],
        ]);
  }),
};

const PAD_ROUTES = PADS.map((pad) => {
  const dy = PAD_ROWS[pad.row];
  return pad.col === 0
    ? designPath(P, [
        [44, 0],
        [62, 0],
        [62, dy],
        [73, dy],
      ])
    : designPath(P, [
        [44, 0],
        [62, 0],
        [62, -10],
        [123, -10],
        [123, dy],
        [135, dy],
      ]);
});

const HITS = {
  request: hitPoints(C, [REQ_PLINTH, REQ_TOKEN], 2),
  gateway: hitPoints(C, [HUB_BASE, HUB_SHAFT, HUB_CAP], 2),
  pads: PADS.map((pad) => hitPoints(C, [pad.box], 2)),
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

export function ProviderRoutingIllustration() {
  return (
    <GuideIllustration guide={GUIDE}>
      {(api) => {
        const highlight = api.active ?? "gateway";
        const isRequest = highlight === "request";
        const isGateway = highlight === "gateway";
        const activePad = PADS.findIndex((pad) => pad.key === highlight);

        return (
          <HairlineScene theme="butter" className="gi-scene">
            {/* ground guides: entry, bus spines, bridge, branches */}
            <HairlinePath
              d={GUIDES.entry}
              className="gi-guide"
              dashed
              tone="mid"
              active={isRequest}
            />
            <HairlinePath d={GUIDES.trunk} className="gi-guide" dashed tone="mid" />
            <HairlinePath d={GUIDES.spine} className="gi-guide" dashed tone="mid" />
            <HairlinePath d={GUIDES.bridge} className="gi-guide" dashed tone="mid" />
            <HairlinePath d={GUIDES.subSpine} className="gi-guide" dashed tone="mid" />
            {GUIDES.branches.map((d, i) => (
              <HairlinePath
                key={`branch-${PADS[i].key}`}
                d={d}
                className="gi-guide"
                dashed
                tone="mid"
                active={activePad === i}
              />
            ))}
            {activePad >= 0 ? (
              <HairlinePath
                d={PAD_ROUTES[activePad]}
                className="gi-guide gi-route"
                dashed
                tone="mid"
                active
                data-guide-route={PADS[activePad].key}
              />
            ) : null}

            {/* request token + plinth */}
            <HairlineSolid
              {...SOLID.requestPlinth}
              active={isRequest}
              raised
              data-guide-solid="request"
            />
            <HairlineSolid
              {...SOLID.requestToken}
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

            {/* tall gateway hub: base, shaft, cap, port ring + dot */}
            <HairlineSolid
              {...SOLID.hubBase}
              active={isGateway}
              raised
              data-guide-solid="gateway"
            />
            <HairlineSolid
              {...SOLID.hubShaft}
              active={isGateway}
              raised
              data-guide-solid="gateway"
            />
            <HairlineSolid
              {...SOLID.hubCap}
              active={isGateway}
              raised
              data-guide-solid="gateway"
            />
            <HairlinePath d={HUB_RING} tone="mid" active={isGateway} />
            <HairlineDot
              cx={HUB_DOT[0]}
              cy={HUB_DOT[1]}
              r={2.8}
              camera={C}
              variant={isGateway ? "dot" : "m"}
            />

            {/* six provider docks, each with its dot code */}
            {PADS.map((pad, i) => {
              const on = activePad === i;
              return (
                <g key={pad.key}>
                  <HairlineSolid
                    {...pad.solid}
                    active={on}
                    raised
                    data-guide-solid={pad.key}
                  />
                  {pad.dots.map((dot, j) => (
                    <HairlineDot
                      key={j}
                      cx={dot[0]}
                      cy={dot[1]}
                      r={2.3}
                      camera={C}
                      variant={on ? "dot" : "m"}
                    />
                  ))}
                </g>
              );
            })}

            {/* static rest-pose hit targets (Hairline rule 01) */}
            <polygon
              className="gi-hit"
              points={HITS.request}
              data-guide-hit="request"
              {...partHandlers(api, "request")}
            />
            <polygon
              className="gi-hit"
              points={HITS.gateway}
              data-guide-hit="gateway"
              {...partHandlers(api, "gateway")}
            />
            {PADS.map((pad, i) => (
              <polygon
                key={`hit-${pad.key}`}
                className="gi-hit"
                points={HITS.pads[i]}
                data-guide-hit={pad.key}
                {...partHandlers(api, pad.key)}
              />
            ))}
          </HairlineScene>
        );
      }}
    </GuideIllustration>
  );
}
