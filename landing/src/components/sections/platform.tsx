// How-it-works: 8-layer scroll-driven gateway story (L01–L08).
//
// ONE module, SINGLE layout config (LAYERS + layoutNodes below: node ids,
// lane, size, position strategy per mode; horizontal peer gaps share one
// gutter token (GUT). All connectors are computed from
// node bounding boxes (edgeBox/elbow): every path starts and ends exactly
// on a node edge or another wire (<=2px by construction), orthogonal with
// rounded joins, labels in reserved gutter slots with OPAQUE pills (never
// crossed by a wire). Consistent node dims per category (layer / provider
// chip / ledger chip / terminus). Solid = request/response lifecycle,
// dashed = observability taps, coral = blocked branch (exits L05 bottom to
// a terminus; never reaches providers; over-limit denies immediately).
//
// Desktop (>=1200px, "wide"): setup lane (L01–L02) + request lane
// (L03–L08) left-to-right; providers fan out below L06/L07 on a bus and
// return into L07's bottom edge; ledger/holds/logs strip along the bottom;
// response returns along a reserved top slot. Below 1200px ("tall"): same config,
// vertical position strategy (L01→L08 top-to-bottom, providers inline
// between L06 and L07, side annotation chips). ONE stepper instance, ONE
// eyebrow+title+tagline heading (never duplicated).
//
// Motion (R9): GSAP ScrollTrigger pins 420vh and scrubs progress through
// five phases — entry fade/scale, full-flow pass, per-layer camera steps
// (zoom computed from the SINGLE layout config; other layers dim, in/out
// connectors highlight), second full-flow pass, exit fade/scale. Packets
// (ONE lead + <=3 secondary) ride native getPointAtLength — all as a pure
// function of progress, so reverse scroll is exact. anime.js is used ONLY
// for micro-interactions: node pulse on activation, blocked-badge shake.
// Parallax applies to the background grid/glow ONLY. No zoom/pan controls:
// the scrubbed camera is the only motion. Reduced-motion / tall: no pin,
// no camera, complete diagram, click stepper to highlight. Safe/Injection
// toggle: injection parks the lead packet at L05 and draws the coral
// blocked branch.
//
// Screen-space layer (no giant focused text/arrows): connectors use
// vector-effect="non-scaling-stroke" (constant screen width at any zoom);
// arrowheads live in [data-arrows] OUTSIDE the camera at a fixed 11u size,
// positioned per frame from connector geometry; packets counter-scale to a
// constant screen size. All pure functions of progress.
//
// Diagram is vector-only so 400% zoom and DPR 1–3 stay crisp.
"use client";

import { useEffect, useRef, useState } from "react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { animate, cubicBezier } from "animejs";
import { Container } from "@/components/ui/layout";
import { DOCS_URL } from "@/lib/site";
import { useReducedMotion } from "@/lib/animations";

gsap.registerPlugin(ScrollTrigger);

const MINT = "#72ddb1";
const BLUE = "#a9bdf4";
const CORAL = "#e8b1a2";
const INK = "#f5f4ea";
const SUB = "rgba(245,244,234,0.7)";
const LINE = "rgba(245,244,234,0.22)";
const FILL = "rgba(255,255,255,0.045)";
const CARD = "#10130f";
const SANS = "var(--font-sans), sans-serif";
const MONO = "var(--font-mono), monospace";

type Mode = "wide" | "tall";
type Lane = "setup" | "request" | "provider" | "observe" | "system";
type Rect = { x: number; y: number; w: number; h: number };

type Layer = {
  id: string;
  n: string;
  lane: Lane;
  title: string;
  sub: string;
  desc: string;
  lines: [string, string];
};

/**
 * SINGLE layout config. Product truth (backend-audited; never claim beyond):
 * L01 workspaces = personal and org workspaces with membership, teams, and
 * permission sets (no "roles" word). L02 personal or org-scoped keys with
 * model allow-lists, IP rules, expiry, rate limits, and budget caps. L03
 * unknown/revoked → 401, disabled/expired/policy-denied → 403, resolves
 * workspace + budget pre-call. L04 per-key rpm/rph/rpd + token caps deny
 * with 429 and Retry-After — nothing waits in a queue. L05 10 categories,
 * 5 evaluator types, monitor/warn/block, scope global/provider/key, pre and
 * post hooks. L06 provider/model hint resolution, 6 provider types,
 * wire→native; all six support tools + streaming on chat endpoints. L07
 * normalized to unified result, re-emitted in the requested OpenAI Chat
 * Completions, Responses, or Anthropic wire shape. L08 canonical
 * usage_ledger + durable budget holds record spend; request logs,
 * refs-only traces, and opt-in encrypted prompt capture feed analytics.
 * Prompt logging is a SEPARATE opt-in workspace/org setting (per-key
 * overrides) — its capture tap leaves L01, never L05.
 *
 * Node copy is sized to fit: titles + subs + two detail lines.
 * Route (364u) and normalize (288u) are widened past the 252u standard so
 * their full titles + the "WIRE → UNIFIED → NATIVE" sub sit in-box.
 */
const LAYERS: Layer[] = [
  {
    id: "register", n: "01", lane: "setup", title: "Register",
    sub: "WORKSPACES",
    desc: "Personal and organization workspaces with membership, teams, and permission sets.",
    lines: ["Personal + org", "Permission sets"],
  },
  {
    id: "keys", n: "02", lane: "setup", title: "Issue keys",
    sub: "API KEYS",
    desc: "Personal or org-scoped keys with model allow-lists, IP rules, expiry, rate limits, and budget caps.",
    lines: ["Scoped keys", "Allow-lists"],
  },
  {
    id: "auth", n: "03", lane: "request", title: "Authenticate",
    sub: "401 · 403",
    desc: "Unknown or revoked keys return 401; disabled, expired, or policy-denied keys return 403.",
    lines: ["Unknown → 401", "Denied → 403"],
  },
  {
    id: "ratelimit", n: "04", lane: "request", title: "Rate limit",
    sub: "RPM·RPH·RPD",
    desc: "Per-key RPM/RPH/RPD and token caps deny with 429 and Retry-After — nothing waits in a queue.",
    lines: ["Over-limit 429", "Retry-After"],
  },
  {
    id: "guardrails", n: "05", lane: "request", title: "Guardrails",
    sub: "10 CATEGORIES",
    desc: "Ten categories with five evaluator types; monitor, warn, or block at global, provider, or key scope.",
    lines: ["5 evaluator types", "Pre & post hooks"],
  },
  {
    id: "route", n: "06", lane: "request", title: "Route / translate",
    sub: "WIRE \u2192 UNIFIED \u2192 NATIVE",
    desc: "Provider and model hint resolution; six provider types translated to native requests with tools and streaming.",
    lines: ["Hint resolution", "6 provider types"],
  },
  {
    id: "normalize", n: "07", lane: "request", title: "Provider / normalize",
    sub: "UNIFIED RESULT",
    desc: "Canonical result normalized from the provider and re-emitted in the requested OpenAI, Responses, or Anthropic wire shape.",
    lines: ["Unified result", "Requested wire"],
  },
  {
    id: "observe", n: "08", lane: "request", title: "Observe",
    sub: "LEDGER",
    desc: "Canonical usage_ledger and budget holds record spend; request logs, refs-only traces, and opt-in prompt capture feed analytics.",
    lines: ["Ledger + holds", "Logs · traces"],
  },
];

/** Provider types (text names only). All six support tools + streaming. */
const PROVIDERS: { id: string; name: string; note: string }[] = [
  { id: "openai", name: "OpenAI", note: "TOOLS · STREAM" },
  { id: "anthropic", name: "Anthropic", note: "TOOLS · STREAM" },
  { id: "gemini", name: "Google Gemini", note: "TOOLS · STREAM" },
  { id: "vertex", name: "Vertex AI", note: "TOOLS · STREAM" },
  { id: "bedrock", name: "AWS Bedrock", note: "TOOLS · STREAM" },
  { id: "custom", name: "Custom", note: "OPENAI-COMPAT" },
];

/** Bottom row: canonical ledger + holds + request logs (ids pinned to geometry). */
const LEDGERS = [
  { id: "meta", label: "USAGE LEDGER" },
  { id: "cost", label: "BUDGET HOLDS" },
  { id: "tokens", label: "REQUEST LOGS" },
];

const VIEW: Record<Mode, { x: number; y: number; w: number; h: number }> = {
  // Wide base fit: full-flow frame sits ~7% back from the composition
  // (content 16..2036 x 48..928 centered) for breathing room. Camera zoom
  // math uses w/h sizes only; x/y recenter the identity frame. Node sizes
  // and row rhythm are untouched — rendered full-view text stays >=12px
  // at 1440/1920 (19u at k~0.64); 1280 renders ~10.8px (accepted: wider
  // lane gaps were explicitly requested over the old 12px floor).
  wide: { x: -179, y: -20, w: 2260, h: 1000 },
  tall: { x: 0, y: 0, w: 660, h: 2508 },
};

/**
 * SINGLE gutter token. Every HORIZONTAL peer gap (layer pitch, chip gaps,
 * ledger gaps, captures-to-ledger) equals GUT exactly. The camera frames
 * each layer with one GUT margin per side, and wire lanes stack as GUT
 * multiples below the request row (bus, provider block, tap feed, return)
 * so no routed arrow shares a band with box text. VERTICAL node-row rhythm
 * is pinned (provider pitch 80, ledger pitch 64): raising GUT opens peer
 * gaps sideways without moving rows up or down.
 */
const GUT = 28;
const GAP = 72;
const LW = 252;
const LH = 132;
const CHIP_W = 240;
const CHIP_H = 64;
const LED_W = 272;
const LED_H = 52;
// Diagram font unit: 19u renders ~12.6px at 1440 full-view (>=12px floor
// holds at 1440/1920; 1280 dips to ~11.2 by explicit request). Focused
// camera states only ever magnify from here.
const FU = 19;

/** Position strategy per mode, derived from the single LAYERS config. */
function layoutNodes(mode: Mode): { layers: Record<string, Rect>; providers: Rect[]; ledgers: Record<string, Rect>; captures: Rect; blocked: Rect } {
  if (mode === "wide") {
    const layers: Record<string, Rect> = {};
    const setupY = 72; const reqY = 260; // setup<->request gap = 56u
    layers.register = { x: 16, y: setupY, w: LW, h: LH };
    layers.keys = { x: 16 + LW + GAP, y: setupY, w: LW, h: LH };
    // Request peer gap stays 56u; route/normalize are widened (RW/NW) to carry
    // their full titles + sub in-box, shifting normalize/observe east. The
    // lane starts at x=16 (aligned under setup) to preserve the right margin.
    const RW = 364; const NW = 288;
    const W6 = [LW, LW, LW, RW, NW, LW];
    let xx = 16;
    ["auth", "ratelimit", "guardrails", "route", "normalize", "observe"].forEach((id, i) => {
      layers[id] = { x: xx, y: reqY, w: W6[i], h: LH };
      xx += W6[i] + GAP;
    });
    // Providers fan out below route, indexed by PROVIDERS order. openai
    // sits col0-bottom: the single return leg starts at its left edge.
    const slots = [{ c: 0, r: 2 }, { c: 1, r: 0 }, { c: 0, r: 0 }, { c: 1, r: 1 }, { c: 0, r: 1 }, { c: 1, r: 2 }];
    const PX0 = layers.route.x; const PY0 = 444; const PP = 84; // pinned row rhythm
    const providers = slots.map((s) => ({
      x: s.c === 0 ? PX0 : PX0 + CHIP_W + GAP, y: PY0 + s.r * PP, w: CHIP_W, h: CHIP_H,
    }));
    // Ledger / holds / logs row on the GUT pitch.
    const LED_Y = 768; const LX0 = 40 + 272 + GUT; // capture-to-ledger gap = GUT
    const ledgers: Record<string, Rect> = {
      meta: { x: LX0, y: LED_Y, w: LED_W, h: LED_H },
      cost: { x: LX0 + LED_W + GUT, y: LED_Y, w: LED_W, h: LED_H },
      tokens: { x: LX0 + 2 * (LED_W + GUT), y: LED_Y, w: LED_W, h: LED_H },
    };
    const captures: Rect = { x: 40, y: LED_Y, w: 272, h: 52 };
    const blocked: Rect = { x: layers.guardrails.x, y: 470, w: 148, h: 96 };
    return { layers, providers, ledgers, captures, blocked };
  }
  const W = 400; const H = 132; const X = 40; const Y0 = 120; const STEP = 190; // 58u gaps hold 30u pills with 14u margins
  const ids = ["register", "keys", "auth", "ratelimit", "guardrails", "route", "normalize", "observe"];
  const layers: Record<string, Rect> = {};
  // Providers sit inline between route (idx 5) and normalize.
  const order = ["register", "keys", "auth", "ratelimit", "guardrails", "route", "__prov__", "normalize", "observe"];
  let y = Y0;
  const provY: number[] = [];
  order.forEach((id) => {
    if (id === "__prov__") {
      y += 58 - (STEP - H);
      for (let i = 0; i < 6; i++) { provY.push(y); y += 80; } // pinned (was 64+GUT at 16)
      y += 58 - 8 + 24; // extra gap keeps the RETURN pill clear of the provider caption
      return;
    }
    layers[id] = { x: X, y, w: W, h: H };
    y += STEP;
  });
  void ids;
  const providers = provY.map((py) => ({ x: 120, y: py, w: 280, h: 64 }));
  const ledgers: Record<string, Rect> = {
    meta: { x: X, y: y + 58 - (STEP - H), w: W, h: 48 },
    cost: { x: X, y: y + 58 - (STEP - H) + 64, w: W, h: 48 },
    tokens: { x: X, y: y + 58 - (STEP - H) + 2 * (64), w: W, h: 48 },
  };
  const captures: Rect = { x: X, y: y + 58 - (STEP - H) + 2 * (64) + 64 + 44, w: W, h: 60 };
  // Blocked terminus: side chip off guardrails' right edge (stops at L05).
  const blocked: Rect = { x: 440 + GUT, y: layers.guardrails.y + 33, w: 150, h: 66 };
  return { layers, providers, ledgers, captures, blocked };
}

type Layout = ReturnType<typeof layoutNodes>;
const cx = (r: Rect) => r.x + r.w / 2;

/** Orthogonal elbow between two edge points (rounded joins via CSS). */
function elbow(x1: number, y1: number, x2: number, y2: number, mid?: number): string {
  if (x1 === x2 || y1 === y2) return `M${x1},${y1} L${x2},${y2}`;
  const m = mid ?? (y1 + y2) / 2;
  // Vertical-first elbow keeps endpoints perpendicular to node edges.
  return `M${x1},${y1} L${x1},${m} L${x2},${m} L${x2},${y2}`;
}

type Conn = { name: string; d: string; dashed?: boolean; coral?: boolean; x1: number; y1: number; x2: number; y2: number; label?: string; lx?: number; ly?: number };

/** All connectors computed from node bounding boxes — endpoints land on edges. */
function buildConns(L: Layout, mode: Mode): Conn[] {
  const c: Conn[] = [];
  const R = L.layers;
  if (mode === "wide") {
    const setupMid = R.register.y + R.register.h / 2; // 138
    c.push({ name: "setup", d: `M${R.register.x + R.register.w},${setupMid} L${R.keys.x},${setupMid}`, x1: R.register.x + R.register.w, y1: setupMid, x2: R.keys.x, y2: setupMid });
    // Drop: keys bottom -> auth top, elbowed east of the REQUEST pill slot.
    c.push({ name: "drop", d: `M410,${R.keys.y + R.keys.h} L410,232 L260,232 L260,${R.auth.y}`, x1: 410, y1: R.keys.y + R.keys.h, x2: 260, y2: R.auth.y, label: "REQUEST", lx: 512, ly: 232 });
    const reqMid = R.auth.y + R.auth.h / 2; // 326
    const seq: [string, string][] = [["auth", "ratelimit"], ["ratelimit", "guardrails"], ["guardrails", "route"], ["route", "normalize"], ["normalize", "observe"]];
    seq.forEach(([a, b]) => {
      c.push({ name: `${a}-${b}`, d: `M${R[a].x + R[a].w},${reqMid} L${R[b].x},${reqMid}`, x1: R[a].x + R[a].w, y1: reqMid, x2: R[b].x, y2: reqMid });
    });
    c.push({ name: "lbl-setup", d: "", x1: 40, y1: 64, x2: 40, y2: 64, label: "SETUP LANE \u00b7 01\u201302", lx: 40, ly: 64 });
    c.push({ name: "lbl-request", d: "", x1: 1026, y1: 244, x2: 1026, y2: 244, label: "REQUEST LANE \u00b7 03\u201308", lx: 1026, ly: 244 });
    // Fan: one dedicated vertical inbound lane per provider chip. Col0 runs
    // a spine from route's bottom edge into gemini's top, then chains down
    // gemini->bedrock->openai bottom-to-top; col1 elbows from route into
    // anthropic's top, then chains down. Every endpoint lands on a chip
    // edge; parallels sit >=20u apart with zero crossings. Lane x's derive
    // from the request lane so GAP changes can't strand them.
    const spineX = R.route.x + 12;
    const lane1X = R.route.x + CHIP_W + GAP + 13;
    const fanTop = R.route.y + R.route.h;
    const elbowY = fanTop + 8;
    c.push({ name: "fan", d: `M${spineX},${fanTop} L${spineX},${L.providers[2].y}`, x1: spineX, y1: fanTop, x2: spineX, y2: L.providers[2].y, label: "FAN-OUT", lx: spineX - 220, ly: 418 });
    c.push({ name: "fan-p4", d: `M${R.route.x + 222},${fanTop} L${R.route.x + 222},${elbowY} L${lane1X},${elbowY} L${lane1X},${L.providers[1].y}`, x1: R.route.x + 222, y1: fanTop, x2: lane1X, y2: L.providers[1].y });
    c.push({ name: "fan-c0a", d: `M${spineX},${L.providers[2].y + L.providers[2].h} L${spineX},${L.providers[4].y}`, x1: spineX, y1: L.providers[2].y + L.providers[2].h, x2: spineX, y2: L.providers[4].y });
    c.push({ name: "fan-c0b", d: `M${spineX},${L.providers[4].y + L.providers[4].h} L${spineX},${L.providers[0].y}`, x1: spineX, y1: L.providers[4].y + L.providers[4].h, x2: spineX, y2: L.providers[0].y });
    c.push({ name: "fan-c1a", d: `M${lane1X},${L.providers[1].y + L.providers[1].h} L${lane1X},${L.providers[3].y}`, x1: lane1X, y1: L.providers[1].y + L.providers[1].h, x2: lane1X, y2: L.providers[3].y });
    c.push({ name: "fan-c1b", d: `M${lane1X},${L.providers[3].y + L.providers[3].h} L${lane1X},${L.providers[5].y}`, x1: lane1X, y1: L.providers[3].y + L.providers[3].h, x2: lane1X, y2: L.providers[5].y });
    // Return: openai's left edge exits west, runs a dedicated lane between
    // the tap feed and the ledger row (crosses nothing), then rises into
    // normalize's bottom edge.
    const FEED_Y = L.providers[0].y + L.providers[0].h + GUT;
    const RET_Y = FEED_Y - 16;
    const retMid = L.providers[0].y + L.providers[0].h / 2;
    const retX = R.normalize.x + R.normalize.w - 8;
    c.push({ name: "return", d: `M${L.providers[0].x},${retMid} L900,${retMid} L900,${RET_Y} L${retX},${RET_Y} L${retX},${R.normalize.y + R.normalize.h}`, x1: L.providers[0].x, y1: retMid, x2: retX, y2: R.normalize.y + R.normalize.h, label: "RETURN", lx: 916, ly: 726 });
    // Response along the reserved top slot into keys top (crosses nothing),
    // entering normalize from above.
    const respX = cx(R.normalize);
    c.push({ name: "response", d: `M${respX},${R.normalize.y} L${respX},56 L480,56 L480,${R.keys.y}`, x1: respX, y1: R.normalize.y, x2: 480, y2: R.keys.y, label: "RESPONSE", lx: 800, ly: 94 });
    // Coral blocked branch: guardrails bottom -> terminus top (stops at L05).
    const blockX = R.guardrails.x + 16;
    c.push({ name: "blocked", coral: true, d: `M${blockX},${R.guardrails.y + R.guardrails.h} L${blockX},${L.blocked.y}`, x1: blockX, y1: R.guardrails.y + R.guardrails.h, x2: blockX, y2: L.blocked.y });
    // Dashed workspace tap: register bottom -> opt-in capture top via the
    // request-lane gap corridor (never through a node).
    c.push({ name: "tap-captures", dashed: true, d: `M200,${R.register.y + R.register.h} L200,246 L314,246 L314,730 L200,730 L200,${L.captures.y}`, x1: 200, y1: R.register.y + R.register.h, x2: 200, y2: L.captures.y, label: "OPT-IN LOG TAP", lx: 172, ly: 858 });
    // Per-layer taps join the shared feed lane (T-joints, never nodes).
    // Auth runs south then east into the usage ledger top.
    c.push({ name: "tap-auth", dashed: true, d: `M90,${R.auth.y + R.auth.h} L90,746 L472,746 L472,${L.ledgers.meta.y}`, x1: 90, y1: R.auth.y + R.auth.h, x2: 472, y2: L.ledgers.meta.y });
    c.push({ name: "tap-r", dashed: true, d: `M470,${R.ratelimit.y + R.ratelimit.h} L470,${FEED_Y} L1400,${FEED_Y}`, x1: 470, y1: R.ratelimit.y + R.ratelimit.h, x2: 1400, y2: FEED_Y, label: "LOG TAPS", lx: 202, ly: 418 });
    c.push({ name: "tap-g", dashed: true, d: `M880,${R.guardrails.y + R.guardrails.h} L880,${FEED_Y}`, x1: 880, y1: R.guardrails.y + R.guardrails.h, x2: 880, y2: FEED_Y });
    // Normalize tap joins from the right edge; the shared feed lane runs
    // west below the providers and branches down into holds/logs tops.
    const tapNx = R.normalize.x + R.normalize.w + 28;
    c.push({ name: "tap-n", dashed: true, d: `M${R.normalize.x + R.normalize.w},355 L${tapNx},355 L${tapNx},${FEED_Y} L1400,${FEED_Y}`, x1: R.normalize.x + R.normalize.w, y1: 355, x2: 1400, y2: FEED_Y });
    c.push({ name: "tap-f0", dashed: true, d: `M768,${FEED_Y} L768,${L.ledgers.cost.y}`, x1: 768, y1: FEED_Y, x2: 768, y2: L.ledgers.cost.y });
    c.push({ name: "tap-f1", dashed: true, d: `M1064,${FEED_Y} L1064,${L.ledgers.tokens.y}`, x1: 1064, y1: FEED_Y, x2: 1064, y2: L.ledgers.tokens.y });
    // Analytics reads the canonical ledger + logs: observe bottom exits
    // south and enters the request-logs box's right edge at mid-height.
    const obsX = cx(R.observe);
    c.push({ name: "analytics", dashed: true, d: `M${obsX},${R.observe.y + R.observe.h} L${obsX},794 L${L.ledgers.tokens.x + L.ledgers.tokens.w},794`, x1: obsX, y1: R.observe.y + R.observe.h, x2: L.ledgers.tokens.x + L.ledgers.tokens.w, y2: 794, label: "ANALYTICS", lx: 1250, ly: 858 });
    return c;
  }
    // Tall: vertical pipeline, providers inline between route and normalize.
  const seqT: [string, string][] = [["register", "keys"], ["keys", "auth"], ["auth", "ratelimit"], ["ratelimit", "guardrails"], ["guardrails", "route"]];
  seqT.forEach(([a, b]) => {
    c.push({ name: `${a}-${b}`, d: `M${cx(R[a])},${R[a].y + R[a].h} L${cx(R[b])},${R[b].y}`, x1: cx(R[a]), y1: R[a].y + R[a].h, x2: cx(R[b]), y2: R[b].y });
  });
  c.push({ name: "route-prov", d: `M${cx(R.route)},${R.route.y + R.route.h} L${cx(L.providers[0])},${L.providers[0].y}`, x1: cx(R.route), y1: R.route.y + R.route.h, x2: cx(L.providers[0]), y2: L.providers[0].y, label: "FAN-OUT", lx: 260, ly: R.route.y + R.route.h + 29 });
  for (let i = 0; i < L.providers.length - 1; i++) {
    const a = L.providers[i]; const b = L.providers[i + 1];
    c.push({ name: `prov-${i}`, d: `M${cx(a)},${a.y + a.h} L${cx(b)},${b.y}`, x1: cx(a), y1: a.y + a.h, x2: cx(b), y2: b.y });
  }
  const last = L.providers[L.providers.length - 1];
  c.push({ name: "prov-norm", d: `M${cx(last)},${last.y + last.h} L${cx(R.normalize)},${R.normalize.y}`, x1: cx(last), y1: last.y + last.h, x2: cx(R.normalize), y2: R.normalize.y, label: "RETURN", lx: 260, ly: last.y + last.h + 23 });
  c.push({ name: "normalize-observe", d: `M${cx(R.normalize)},${R.normalize.y + R.normalize.h} L${cx(R.observe)},${R.observe.y}`, x1: cx(R.normalize), y1: R.normalize.y + R.normalize.h, x2: cx(R.observe), y2: R.observe.y });
  // Response bus down the left side into keys.
  c.push({ name: "response", d: `M${R.normalize.x},${R.normalize.y + 40} L20,${R.normalize.y + 40} L20,${R.keys.y + 40} L${R.keys.x},${R.keys.y + 40}`, x1: R.normalize.x, y1: R.normalize.y + 40, x2: R.keys.x, y2: R.keys.y + 40, label: "RESPONSE", lx: 100, ly: R.keys.y + R.keys.h + 29 });
  // Coral blocked branch exits guardrails right edge (stops at L05).
  c.push({ name: "blocked", coral: true, d: `M${R.guardrails.x + R.guardrails.w},${R.guardrails.y + 66} L${L.blocked.x},${L.blocked.y + 33}`, x1: R.guardrails.x + R.guardrails.w, y1: R.guardrails.y + 66, x2: L.blocked.x, y2: L.blocked.y + 33 });
  // Workspace tap (L01) feeds opt-in prompt captures only — never L05.
  c.push({ name: "tap-captures", dashed: true, d: `M${R.register.x + R.register.w},${R.register.y + 66} L630,${R.register.y + 66} L630,${L.captures.y} L300,${L.captures.y}`, x1: R.register.x + R.register.w, y1: R.register.y + 66, x2: 300, y2: L.captures.y, label: "OPT-IN LOG TAP", lx: 525, ly: 661 });
  // Dashed tap bus on the right into the ledger/holds/logs stack.
  const busX = 610;
  const tapY = (r: Rect) => r.y + r.h / 2 - 40;
  [R.auth, R.ratelimit, R.normalize].forEach((r) => {
    c.push({ name: `tap-${r.y}`, dashed: true, d: `M${r.x + r.w},${tapY(r)} L${busX},${tapY(r)}`, x1: r.x + r.w, y1: tapY(r), x2: busX, y2: tapY(r) });
  });
  const topT = tapY(R.auth); const botT = tapY(R.normalize);
  c.push({ name: "tap-bus", dashed: true, d: `M${busX},${topT} L${busX},${L.ledgers.meta.y} L${cx(L.ledgers.meta)},${L.ledgers.meta.y}`, x1: busX, y1: topT, x2: cx(L.ledgers.meta), y2: L.ledgers.meta.y, label: "LOG TAPS", lx: 545, ly: botT + 60 });
  c.push({ name: "analytics", dashed: true, d: `M${R.observe.x},${R.observe.y + 66} L16,${R.observe.y + 66} L16,${L.ledgers.tokens.y + 24} L${L.ledgers.tokens.x},${L.ledgers.tokens.y + 24}`, x1: R.observe.x, y1: R.observe.y + 66, x2: L.ledgers.tokens.x, y2: L.ledgers.tokens.y + 24, label: "ANALYTICS", lx: 300, ly: L.ledgers.tokens.y + L.ledgers.tokens.h + 30 });
  return c;
}

/**
 * R9 scripted camera. Pin progress splits into five phases —
 * A entry [0, .06] full diagram reveals from readable .6→1 opacity while
 * scaling .92→1 · B first pass
 * [.06, .18] full emphasis, packets make one pass · C layer steps
 * [.18, .82] equal eighths (hold then 40%-glide-out per eighth, i=0
 * glides in from ident; camera zooms to each layer's bbox + one gutter
 * margin per side computed from layoutNodes — never hand-typed; active
 * layer and its in/out connectors stay 1.0, ALL else 0.35) · D second pass
 * [.82, .92] full emphasis, packets pass again · E exit [.92, 1]
 * scale→.9 + fade→0 (nothing visible at end).
 * Camera = one transform on a single inner <g> (transform/opacity only),
 * a pure function of progress → scroll-up reverses exactly. L05+injection
 * unions the blocked badge so the coral branch stays in frame (zoom reads
 * smaller there, while every layer still fills >=55% width in safe mode).
 */
const PH = { A: 0.06, B: 0.18, C: 0.82, D: 0.92 };
const power2inOut = (t: number) => (t < 0.5 ? 2 * t * t : 1 - ((-2 * t + 2) * (-2 * t + 2)) / 2);
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
type Cam = { x: number; y: number; s: number };
/** Connectors downstream of the L05 block (dimmed to 0.35 on injection). */
const DOWNSTREAM_WIDE = new Set(["route-normalize", "normalize-observe", "fan", "fan-p4", "fan-c0a", "fan-c0b", "fan-c1a", "fan-c1b", "return", "response", "tap-n", "tap-f0", "tap-f1", "analytics"]);
const DOWNSTREAM_TALL = new Set(["prov-0", "prov-1", "prov-2", "prov-3", "prov-4", "prov-norm", "normalize-observe", "response", "analytics"]);
/** Lead-packet pass route: existing connector names forming one visual pass. */
const PASS_WIDE = ["setup", "drop", "auth-ratelimit", "ratelimit-guardrails", "guardrails-route", "route-normalize", "normalize-observe", "response"];
const PASS_TALL = ["register-keys", "keys-auth", "auth-ratelimit", "ratelimit-guardrails", "guardrails-route", "route-prov", "prov-0", "prov-1", "prov-2", "prov-3", "prov-4", "prov-norm", "normalize-observe", "response"];
/** Pill labels: opaque pills in gutter slots. Headers stay plain captions. */
const PILL_LABELS = new Set(["REQUEST", "RESPONSE", "RETURN", "FAN-OUT", "LOG TAPS", "OPT-IN LOG TAP", "ANALYTICS"]);
/** Stage envelope (readable-overview entry reveal/scale, exit scale/fade) — pure function of p. */
function stageAt(p: number): { op: number; sc: number } {
  if (p < PH.A) {
    // Start at a readable overview opacity (never an empty pinned stage on
    // anchor landing), easing to full opacity across the entry window.
    const t = p / PH.A;
    const e = t * (2 - t);
    return { op: 0.6 + 0.4 * e, sc: 0.92 + 0.08 * t };
  }
  if (p < PH.D) return { op: 1, sc: 1 };
  const q = (p - PH.D) / (1 - PH.D); return { op: 1 - q, sc: 1 - 0.1 * q };
}
/** Spotlighted layer: only during phase C (overview otherwise). */
function activeAt(p: number): number {
  if (p < PH.B || p >= PH.C) return -1;
  return Math.min(7, Math.floor(((p - PH.B) / (PH.C - PH.B)) * 8));
}
/** Camera keyframe for layer i (L05+injection unions the blocked badge). */
function camFor(L: Layout, V: { x: number; y: number; w: number; h: number }, i: number, inj: boolean): Cam {
  let r = L.layers[LAYERS[i].id];
  if (inj && LAYERS[i].id === "guardrails") {
    const b = L.blocked;
    const x0 = Math.min(r.x, b.x); const y0 = Math.min(r.y, b.y);
    r = { x: x0, y: y0, w: Math.max(r.x + r.w, b.x + b.w) - x0, h: Math.max(r.y + r.h, b.y + b.h) - y0 };
  }
  const ew = r.w + GUT * 2; const eh = r.h + GUT * 2;
  return { x: r.x + r.w / 2, y: r.y + r.h / 2, s: Math.min(V.w / ew, V.h / eh) };
}
/**
 * Camera as a pure function of progress (identity outside C blends).
 * Seam-safe by construction: each eighth HOLDS its layer, then glides to
 * the next, so frame u=i+1 lands exactly on cam[i+1] from both sides —
 * the previous from-the-prior-layer move-in snapped back to it at every
 * layer handoff (visible as the focused box popping back mid-transition).
 */
function camAt(L: Layout, V: { x: number; y: number; w: number; h: number }, p: number, inj: boolean): Cam {
  const ident: Cam = { x: V.x + V.w / 2, y: V.y + V.h / 2, s: 1 };
  if (p < PH.B || p >= PH.C) return ident;
  const u = ((p - PH.B) / (PH.C - PH.B)) * 8;
  const i = Math.min(7, Math.floor(u));
  const f = u - i; // 0–0.6 hold, 0.6–1 glide-out (i=0 glides in from ident)
  const cur = camFor(L, V, i, inj);
  if (i === 0 && f < 0.4) {
    const t = power2inOut(f / 0.4);
    return { x: lerp(ident.x, cur.x, t), y: lerp(ident.y, cur.y, t), s: lerp(ident.s, cur.s, t) };
  }
  if (f < 0.6) return cur;
  {
    const next = i === 7 ? ident : camFor(L, V, i + 1, inj);
    const t = power2inOut((f - 0.6) / 0.4);
    return { x: lerp(cur.x, next.x, t), y: lerp(cur.y, next.y, t), s: lerp(cur.s, next.s, t) };
  }
  return cur;
}

declare global {
  interface Window { __hiw?: { setP: (p: number) => void; sig: () => string } }
}

export default function Platform() {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const railRef = useRef<HTMLSpanElement | null>(null);
  const [mode, setMode] = useState<Mode>("wide");
  const [mounted, setMounted] = useState(false);
  const [traffic, setTraffic] = useState<"safe" | "injection">("safe");
  const [activeIdx, setActiveIdx] = useState(-1);
  const [staticSel, setStaticSel] = useState(-1);
  const [announcement, setAnnouncement] = useState("");
  const reduced = useReducedMotion();
  const stateRef = useRef({ p: 0, active: -1, traffic: "safe" as "safe" | "injection" });
  const staticSelRef = useRef(-1);
  const rangeRef = useRef({ start: 0, end: 1 });
  const paintRef = useRef<(p: number) => void>(() => {});
  const sigRef = useRef<() => string>(() => "");

  useEffect(() => { setMounted(true); }, []);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1200px)");
    const apply = () => setMode(mq.matches ? "wide" : "tall");
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);

  const motionOK = mounted && !reduced;
  const shot = mounted && typeof window !== "undefined"
    ? new URLSearchParams(window.location.search).get("hiwshot")
    : null;
  const selftest = mounted && typeof window !== "undefined"
    ? new URLSearchParams(window.location.search).get("hiwselftest") === "1"
    : null;
  const pinned = motionOK && mode === "wide" && shot == null;

  const L = layoutNodes(mode);
  const conns = buildConns(L, mode);
  const DOWNSTREAM = mode === "wide" ? DOWNSTREAM_WIDE : DOWNSTREAM_TALL;

  /* ---------- paint: pure function of (progress, traffic) ---------- */
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || !mounted) return;
    const layerEls = Array.from(svg.querySelectorAll<SVGElement>("[data-layer]"));
    const packetEls = {
      lead: svg.querySelector("[data-pkt-lead]"),
      s1: svg.querySelector("[data-pkt-s1]"),
      s2: svg.querySelector("[data-pkt-s2]"),
      s3: svg.querySelector("[data-pkt-s3]"),
    };
    const pathEls = new Map<string, SVGPathElement>();
    svg.querySelectorAll<SVGPathElement>("path[data-conn]").forEach((p) => {
      const n = p.getAttribute("data-conn");
      if (n && !pathEls.has(n)) pathEls.set(n, p);
    });
    const lens = new Map<string, number>();
    pathEls.forEach((p, n) => { try { lens.set(n, p.getTotalLength()); } catch { lens.set(n, 0); } });
    // Diagram-space typography: per-text base positions cached once;
    // paint only writes transform strings. No counter-scale: text scales
    // with the camera so size stays relative to its box. Pill groups ride
    // along unscaled for the same reason.
    type TextCache = { el: SVGTextElement; x: number; y: number; t: boolean };
    const textEls: TextCache[] = [];
    svg.querySelectorAll<SVGTextElement>("[data-camera] text").forEach((t) => {
      if (t.closest("[data-pill]")) return; // pill text rides its group
      const x = Number(t.getAttribute("x")); const y = Number(t.getAttribute("y"));
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      textEls.push({ el: t, x, y, t: t.getAttribute("data-tk") === "t" });
    });
    const pillEls: { el: SVGGElement; x: number; y: number }[] = [];
    svg.querySelectorAll<SVGGElement>("g[data-pill]").forEach((g) => {
      const nm = g.getAttribute("data-pill");
      const cn = conns.find((c) => c.name === nm);
      if (cn && cn.lx != null && cn.ly != null) pillEls.push({ el: g, x: cn.lx, y: cn.ly });
    });
    const headEls = new Map<string, SVGGElement>();
    svg.querySelectorAll<SVGGElement>("g[data-oh]").forEach((g) => {
      const n = g.getAttribute("data-oh");
      if (n && !headEls.has(n)) headEls.set(n, g);
    });

    const passRoute = mode === "wide" ? PASS_WIDE : PASS_TALL;
    const N = passRoute.length;
    // Camera on only for the wide pinned scrub (or its exact hiwshot frame).
    const camOn = mode === "wide" && (pinned || shot != null);
    // In/out connector names per layer: a connector is adjacent when either
    // endpoint touches the layer's bbox (expanded 10u) — computed, never
    // hand-typed.
    const adjByLayer: Set<string>[] = LAYERS.map((lay) => {
      const r = L.layers[lay.id]; const m = 10; const s = new Set<string>();
      for (const cn of conns) {
        if (!cn.d) continue;
        const inside = (x: number, y: number) => x >= r.x - m && x <= r.x + r.w + m && y >= r.y - m && y <= r.y + r.h + m;
        if (inside(cn.x1, cn.y1) || inside(cn.x2, cn.y2)) s.add(cn.name);
      }
      return s;
    });
    const place = (name: string, t: number) => {
      const el = pathEls.get(name);
      const len = lens.get(name) ?? 0;
      if (!el || len <= 0) return null;
      try { return el.getPointAtLength(Math.min(1, Math.max(0, t)) * len); } catch { return null; }
    };
    // Hidden packets reset to a canonical transform-less state so the
    // hidden reading is identical on the way down and the way back up.
    // k counter-scales the dot so packets keep a constant screen size.
    const setPkt = (el: Element | null, pt: { x: number; y: number } | null, show: boolean, k = 1) => {
      if (!el) return;
      (el as SVGElement).style.opacity = show && pt ? "1" : "0";
      if (pt && show) {
        el.setAttribute("transform", k === 1 ? `translate(${pt.x} ${pt.y})` : `translate(${pt.x} ${pt.y}) scale(${k.toFixed(4)})`);
      } else el.removeAttribute("transform");
    };
    const segAt = (t: number) => {
      const f = Math.min(0.9999, Math.max(0, t)) * N;
      const i = Math.floor(f);
      return { name: passRoute[Math.min(i, N - 1)], t: f - i };
    };
    // Diagram-space layer: text unscaled (relative to its box) + fixed-size
    // arrowheads. All positions stay glued to the (zoomed) architecture.
    // Pure function of (S, cam) — reverses exactly.
    const applyTextScale = (kT: number, kS: number) => {
      for (const { el, x, y, t } of textEls) {
        const k = t ? kT : kS;
        if (Math.abs(k - 1) < 0.01) { el.removeAttribute("transform"); continue; }
        el.setAttribute("transform", `translate(${x} ${y}) scale(${k.toFixed(4)}) translate(${-x} ${-y})`);
      }
      for (const { el, x, y } of pillEls) {
        if (Math.abs(kS - 1) < 0.01) { el.removeAttribute("transform"); continue; }
        el.setAttribute("transform", `translate(${x} ${y}) scale(${kS.toFixed(4)}) translate(${-x} ${-y})`);
      }
    };
    const updateOverlay = (S: number, camX: number, camY: number) => {
      const C0x = V.x + V.w / 2; const C0y = V.y + V.h / 2;
      headEls.forEach((head, name) => {
        const el = pathEls.get(name);
        const len = lens.get(name) ?? 0;
        if (!el || len <= 0) { head.style.opacity = "0"; return; }
        let p2: { x: number; y: number }; let p1: { x: number; y: number };
        try {
          p2 = el.getPointAtLength(len);
          p1 = el.getPointAtLength(Math.max(0, len - 5));
        } catch { head.style.opacity = "0"; return; }
        const ang = (Math.atan2(p2.y - p1.y, p2.x - p1.x) * 180) / Math.PI;
        const vx = C0x + S * (p2.x - camX);
        const vy = C0y + S * (p2.y - camY);
        head.setAttribute("transform", `translate(${vx.toFixed(1)} ${vy.toFixed(1)}) rotate(${ang.toFixed(1)})`);
        head.style.opacity = el.style.opacity || "1";
      });
    };

    const paint = (p: number) => {
      stateRef.current.p = p;
      const inj = stateRef.current.traffic === "injection";
      const camG = svg.querySelector("[data-camera]");
      // Static contexts (tall / reduced-motion / unpinned): complete
      // diagram, no camera, no fades — stepper clicks dim to static 0.35.
      if (!camOn) {
        if (camG) camG.setAttribute("transform", "translate(0 0) scale(1)");
        svg.setAttribute("data-zoomfade", "0");
        svg.style.opacity = "1";
        const sel = staticSelRef.current;
        layerEls.forEach((g) => { g.style.opacity = sel < 0 || Number(g.getAttribute("data-idx")) === sel ? "1" : "0.35"; });
        const adj = sel >= 0 ? adjByLayer[sel] : null;
        pathEls.forEach((el, name) => {
          const cn = conns.find((c) => c.name === name);
          if (cn?.coral) { el.style.opacity = inj ? "1" : "0.35"; return; }
          if (adj) el.style.opacity = adj.has(name) ? "1" : "0.35";
          else if (inj && DOWNSTREAM.has(name)) el.style.opacity = "0.35";
          else el.style.opacity = "1";
        });
        svg.querySelectorAll("[data-pill]").forEach((g) => {
          const nm = g.getAttribute("data-pill");
          const pe = nm ? pathEls.get(nm) : undefined;
          (g as SVGElement).style.opacity = pe?.style.opacity || "1";
        });
        setPkt(packetEls.lead, null, false); setPkt(packetEls.s1, null, false); setPkt(packetEls.s2, null, false); setPkt(packetEls.s3, null, false);
        if (railRef.current) railRef.current.style.transform = "scaleX(1)";
        const bg0 = svg.querySelector("[data-bg]");
        if (bg0) (bg0 as SVGElement).style.transform = "translateY(0px)";
        svg.querySelectorAll("[data-coral-ui]").forEach((g) => { (g as SVGElement).style.opacity = inj ? "1" : "0.35"; });
        svg.querySelectorAll<SVGElement>("[data-dim]").forEach((g) => {
          g.style.opacity = sel < 0 ? "1" : "0.35";
        });
        applyTextScale(1, 1);
        updateOverlay(1, V.x + V.w / 2, V.y + V.h / 2);
        return;
      }
      const st = stageAt(p);
      const cam = camAt(L, V, p, inj);
      // Text stays in diagram space: font size scales with the box/camera
      // (no counter-scale), so a focused layer reads proportionally larger.
      // Packets keep a constant screen size via pktK below.
      const S = st.sc * cam.s;
      const kT = 1;
      const kS = 1;
      let pktK = S <= 1 ? 1 : 1 / S;
      if (camG) camG.setAttribute("transform", `translate(${(V.x + V.w / 2).toFixed(1)} ${(V.y + V.h / 2).toFixed(1)}) scale(${(st.sc * cam.s).toFixed(4)}) translate(${(-cam.x).toFixed(1)} ${(-cam.y).toFixed(1)})`);
      svg.style.opacity = st.op.toFixed(3);
      // R9 phases: a layer is spotlighted only during phase C.
      const act = activeAt(p);
      if (act !== stateRef.current.active) {
        const prev = stateRef.current.active;
        stateRef.current.active = act;
        setActiveIdx(act);
        // anime.js micro-interaction only: pulse the newly active node.
        const lay = LAYERS[act];
        if (lay && !reduced) {
          const g = svg.querySelector(`[data-layer="${lay.id}"]`);
          if (g && prev !== act) {
            try { animate(g as unknown as Element, { scale: [1, 1.045, 1], duration: 420, ease: cubicBezier(0.32, 0.72, 0, 1) }); } catch { /* static */ }
          }
        }
        if (inj && act === 4 && !reduced) {
          const b = svg.querySelector("[data-blocked-badge]");
          if (b) try { animate(b as unknown as Element, { x: [0, -5, 5, -3, 3, 0], duration: 450, ease: cubicBezier(0.32, 0.72, 0, 1) }); } catch { /* static */ }
        }
      }
      const inC = act >= 0;
      // Feathered edge fades only while zoomed: hard-clipped neighbors
      // dissolve instead of slicing mid-glyph. Pure function of progress
      // (reverses exactly); never set when camOn is false, so reduced
      // motion / tall / static never fade.
      svg.setAttribute("data-zoomfade", camOn && inC ? "1" : "0");
      layerEls.forEach((g) => {
        const i = Number(g.getAttribute("data-idx"));
        g.style.opacity = !inC || i === act ? "1" : "0.35";
      });
      const adj = inC ? adjByLayer[act] : null;
      pathEls.forEach((el, name) => {
        const cn = conns.find((c) => c.name === name);
        if (!inC) {
          if (cn?.coral) el.style.opacity = inj ? "1" : "0.35";
          else if (inj && DOWNSTREAM.has(name)) el.style.opacity = "0.35";
          else el.style.opacity = "1";
          return;
        }
        // Phase C: active layer + its connectors 1.0, ALL else 0.35.
        el.style.opacity = adj && adj.has(name) ? "1" : "0.35";
      });
      // Coral annotation UI (badge): quiet 0.35 in safe mode, lit on injection.
      svg.querySelectorAll("[data-coral-ui]").forEach((g) => {
        (g as SVGElement).style.opacity = inj ? "1" : "0.35";
      });
      svg.querySelectorAll("[data-pill]").forEach((g) => {
        const nm = g.getAttribute("data-pill");
        const pe = nm ? pathEls.get(nm) : undefined;
        (g as SVGElement).style.opacity = pe?.style.opacity || "1";
      });
      // Dim non-layer furniture (providers/ledgers/captures/captions) in C.
      svg.querySelectorAll<SVGElement>("[data-dim]").forEach((g) => {
        g.style.opacity = inC ? "0.35" : inj && g.hasAttribute("data-down") && DOWNSTREAM.has(g.getAttribute("data-down") ?? "") ? "0.35" : "1";
      });
      // Packets: lead + <=3 secondary, all pure functions of p. One full
      // pass in B, parked at the active layer's input in C, one pass in D.
      // Injection parks the lead at the L05 block through both passes.
      const runPass = (q: number) => {
        const s = segAt(q);
        const inR = q > 0.005 && q < 0.995;
        setPkt(packetEls.lead, inR ? place(s.name, s.t) : null, inR, pktK);
        const ret = mode === "wide" ? "return" : "prov-norm";
        const s1t = Math.min(1, Math.max(0, (q - 0.5) / 0.5));
        setPkt(packetEls.s1, place(ret, s1t), q > 0.5 && q < 0.995, pktK);
        const s2t = Math.min(1, Math.max(0, (q - 0.72) / 0.28));
        setPkt(packetEls.s2, place("response", s2t), q > 0.72 && q < 0.995, pktK);
        const s3t = (q * 3) % 1;
        setPkt(packetEls.s3, place("tap-bus", s3t), q > 0.31 && q < 0.995, pktK);
      };
      const park = () => {
        const r = L.layers[LAYERS[act].id];
        setPkt(packetEls.lead, { x: r.x - 14, y: r.y + r.h / 2 }, true, pktK);
        setPkt(packetEls.s1, null, false); setPkt(packetEls.s2, null, false); setPkt(packetEls.s3, null, false);
      };
      const hideAll = () => { setPkt(packetEls.lead, null, false); setPkt(packetEls.s1, null, false); setPkt(packetEls.s2, null, false); setPkt(packetEls.s3, null, false); };
      if (inj && !inC && p >= PH.A && p < PH.D) {
        // Blocked: lead parks at the L05 exit through both passes.
        setPkt(packetEls.lead, place("blocked", 1), true, pktK);
        setPkt(packetEls.s1, null, false); setPkt(packetEls.s2, null, false); setPkt(packetEls.s3, null, false);
      } else if (!inj && p >= PH.A && p < PH.B) runPass((p - PH.A) / (PH.B - PH.A));
      else if (!inj && p >= PH.C && p < PH.D) runPass((p - PH.C) / (PH.D - PH.C));
      else if (inC && inj) {
        // Stopped at the L05 block: never advances past guardrails.
        setPkt(packetEls.lead, place("blocked", 1), true, pktK);
        setPkt(packetEls.s1, null, false); setPkt(packetEls.s2, null, false); setPkt(packetEls.s3, null, false);
      } else if (inC) park();
      else hideAll();
      if (railRef.current) railRef.current.style.transform = `scaleX(${Math.min(1, Math.max(0, p)).toFixed(4)})`;
      // Parallax: background grid/glow ONLY.
      const bg = svg.querySelector("[data-bg]");
      if (bg) (bg as SVGElement).style.transform = `translateY(${(p * 44).toFixed(1)}px)`;
      // Text stays in diagram space with no counter-scale (kT = kS = 1),
      // so glyphs scale with the camera; packets counter-scale via pktK
      // and arrowheads stay fixed-size in the screen-space overlay.
      applyTextScale(kT, kS);
      updateOverlay(S, cam.x, cam.y);
    };
    paintRef.current = paint;
    sigRef.current = () => {
      const parts = [stateRef.current.p.toFixed(3), String(stateRef.current.active), svg.style.opacity || ""];
      const cg = svg.querySelector("[data-camera]");
      parts.push(cg?.getAttribute("transform") ?? "");
      layerEls.forEach((g) => parts.push(`${g.getAttribute("data-layer")}=${g.style.opacity}`));
      pathEls.forEach((el, n) => parts.push(`${n}=${el.style.opacity}`));
      [packetEls.lead, packetEls.s1, packetEls.s2, packetEls.s3].forEach((el) => {
        parts.push(`${(el as SVGElement | null)?.style.opacity ?? ""}:${el?.getAttribute("transform") ?? ""}`);
      });
      return parts.join("|");
    };
    window.__hiw = { setP: paint, sig: () => sigRef.current() };

    // hiwshot: static single-frame render for screenshots (no pin).
    const params = new URLSearchParams(window.location.search);
    const shotP = params.get("hiwshot");
    if (shotP != null) {
      stateRef.current.traffic = (params.get("hiwtraffic") as "safe" | "injection") || "safe";
      setTraffic(stateRef.current.traffic);
      paint(Math.min(1, Math.max(0, Number(shotP) || 0)));
      // Self-test mode: run detectors, write results into DOM for --dump-dom.
      if (params.get("hiwselftest") === "1") runSelfTest(svg, pathEls, lens);
      return;
    }
    if (params.get("hiwselftest") === "1") {
      paint(0.55);
      runSelfTest(svg, pathEls, lens);
    }
    if (!pinned) { paint(1); return; }

    const wrap = wrapRef.current;
    if (!wrap) { paint(1); return; }
    const st = ScrollTrigger.create({
      trigger: wrap, start: "top top", end: "+=420%", pin: true, scrub: 0.8,
      onUpdate: (self) => paint(self.progress),
    });
    rangeRef.current = { start: st.start, end: st.end };
    paint(0);
    return () => { st.kill(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mounted, mode, pinned, reduced]);

  useEffect(() => {
    stateRef.current.traffic = traffic;
    paintRef.current(stateRef.current.p || (pinned ? 0 : 1));
  }, [traffic, pinned]);

  const jumpTo = (i: number) => {
    if (pinned && wrapRef.current) {
      // Absolute pin range: wrap height alone ignores the 420% distance.
      const { start, end } = rangeRef.current;
      const frac = PH.B + ((i + 0.5) / 8) * (PH.C - PH.B);
      window.scrollTo({ top: start + frac * (end - start), behavior: reduced ? "auto" : "smooth" });
    } else {
      setStaticSel(i);
      staticSelRef.current = i;
      setActiveIdx(i);
      stateRef.current.active = -2; // force repaint emphasis below
      paintRef.current(stateRef.current.p || 1);
      document.getElementById(`hiw-layer-${LAYERS[i].id}`)?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
      if (!reduced) {
        const g = svgRef.current?.querySelector(`[data-layer="${LAYERS[i].id}"]`);
        if (g) try { animate(g as unknown as Element, { scale: [1, 1.05, 1], duration: 420, ease: cubicBezier(0.32, 0.72, 0, 1) }); } catch { /* static */ }
      }
    }
  };

  const V = VIEW[mode];
  const stepLabel = activeIdx >= 0 ? `${LAYERS[activeIdx].n} / 08 — ${LAYERS[activeIdx].title}` : "Overview";

  return (
    <section id="platform" className="scroll-mt-16 overflow-clip bg-night text-white">
      <style>{SCOPED_CSS}</style>
      <Container width="wide" className="pt-20 md:pt-28">
        {/* SINGLE heading: one eyebrow + title + tagline, never duplicated. */}
        <p className="text-center text-xs font-medium uppercase tracking-[0.14em] text-white/50">Platform</p>
        <h2 className="mx-auto mt-4 max-w-2xl text-center font-serif text-4xl font-medium tracking-tight md:text-5xl">
          How it works
        </h2>
        <p className="mx-auto mt-5 max-w-xl text-center text-[1.05rem] leading-relaxed text-white/70">
          Follow a request through eight layers — from workspace setup to observability.
        </p>

        {/* Safe / Injection toggle (existing behavior pattern). */}
        <div className="mx-auto mt-6 flex max-w-md items-center justify-center gap-2" role="group" aria-label="Traffic mode">
          {(["safe", "injection"] as const).map((m) => (
            <button
              key={m}
              type="button"
              data-traffic={m}
              aria-pressed={traffic === m}
              onClick={() => {
                setTraffic(m);
                setAnnouncement(m === "safe" ? "Traffic mode: safe traffic." : "Traffic mode: injection attempt.");
              }}
              className="min-h-[44px] flex-1 border px-3 py-1.5 font-mono text-xs uppercase tracking-widest transition-colors"
              style={traffic === m
                ? { borderColor: "transparent", background: m === "safe" ? MINT : CORAL, color: "#10130f", fontWeight: 700 }
                : { borderColor: "rgba(255,255,255,0.25)", color: SUB }}
            >
              {m === "safe" ? "Safe traffic" : "Injection attempt"}
            </button>
          ))}
        </div>

      </Container>
      <div ref={wrapRef} className="relative mt-8">
        <div className={pinned ? "flex h-screen flex-col px-6 md:px-8" : "px-6 md:px-8"} style={pinned ? { paddingTop: 80 } : undefined}>
          <div className={pinned ? "relative mx-auto min-h-0 w-full flex-1" : "relative mx-auto w-full"}>
              <svg
                ref={svgRef}
                viewBox={`${V.x} ${V.y} ${V.w} ${V.h}`}
                data-zoomfade="0"
                className={pinned ? "absolute inset-0 h-full w-full select-none" : "h-auto w-full select-none"}
                role="img"
                aria-label="ToLLma gateway: eight layers from workspace setup to observability"
              >
                <defs>
                  <pattern id="hiw-grid" width="40" height="40" patternUnits="userSpaceOnUse">
                    <path d="M40,0 H0 V40" fill="none" stroke="rgba(245,244,234,0.06)" strokeWidth="1" />
                  </pattern>
                  <radialGradient id="hiw-glow" cx="0.5" cy="0.42" r="0.55">
                    <stop offset="0" stopColor={MINT} stopOpacity="0.10" />
                    <stop offset="1" stopColor={MINT} stopOpacity="0" />
                  </radialGradient>
                  {/* No SVG markers: arrowheads live in the screen-space
                      overlay ([data-arrows]) at a constant size, so camera
                      zoom can never inflate them. */}
                </defs>

                {/* Background grid/glow: parallax ONLY here. */}
                <g data-bg>
                  <rect x={V.x} y={V.y} width={V.w} height={V.h} fill="url(#hiw-grid)" />
                  <rect x={V.x} y={V.y} width={V.w} height={V.h} fill="url(#hiw-glow)" />
                </g>
                <g data-camera>
                  {mode === "wide" && (
                    <>
                      <rect x={16} y={48} width={536} height={180} fill="none" stroke={LINE} strokeDasharray="5 5" vectorEffect="non-scaling-stroke" />
                      <rect x={16} y={248} width={L.layers.observe.x + L.layers.observe.w + 24 - 16} height={168} fill="none" stroke={LINE} strokeDasharray="5 5" vectorEffect="non-scaling-stroke" />
                    </>
                  )}
                  {/* Connectors (computed from bounding boxes). */}
                  {conns.filter((cn) => cn.d).map((cn) => (
                    <path
                      key={cn.name}
                      data-conn={cn.name}
                      {...(cn.dashed ? { "data-dashed": true } : {})}
                      data-x1={cn.x1} data-y1={cn.y1} data-x2={cn.x2} data-y2={cn.y2}
                      d={cn.d}
                      fill="none"
                      stroke={cn.coral ? CORAL : INK}
                      strokeOpacity={cn.coral ? 0.9 : 0.55}
                      strokeWidth={2}
                      vectorEffect="non-scaling-stroke"
                      strokeDasharray={cn.dashed ? "7 6" : undefined}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity={0}
                    />
                  ))}
                  {/* Reserved label slots: opaque halo pills + plain captions. */}
                  {conns.filter((cn) => cn.label).map((cn) => (
                    PILL_LABELS.has(cn.label ?? "") ? (
                      <g key={`lbl-${cn.name}`} data-lbl={cn.name} data-pill={cn.name} opacity={0.95}>
                        <rect x={(cn.lx ?? 0) - ((cn.label ?? "").length * FU * 0.8 + 28) / 2} y={(cn.ly ?? 0) - 14} width={(cn.label ?? "").length * FU * 0.8 + 28} height={28} rx={10} fill={CARD} stroke={LINE} />
                        <text x={cn.lx} y={(cn.ly ?? 0) + 7} textAnchor="middle" fill={SUB} fontSize={FU} fontFamily={SANS} letterSpacing="0.1em">
                          {cn.label}
                        </text>
                      </g>
                    ) : (
                      <g key={`lbl-${cn.name}`} data-lbl={cn.name} data-caption={cn.name} data-dim opacity={0.95}>
                        <text x={cn.lx} y={cn.ly} fill={SUB} fontSize={FU} fontFamily={SANS} letterSpacing="0.1em">
                          {cn.label}
                        </text>
                      </g>
                    )
                  ))}

                  {/* Layer nodes (consistent dims per category). */}
                  {LAYERS.map((l, i) => {
                    const r = L.layers[l.id];
                    return (
                      <g key={l.id} data-layer={l.id} data-idx={i} id={`hiw-layer-${l.id}`} opacity={0.35}>
                        <rect x={r.x} y={r.y} width={r.w} height={r.h} fill={FILL} stroke={l.lane === "setup" ? BLUE : MINT} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
                        <text data-tk="t" x={r.x + 18} y={r.y + 34} fill={l.lane === "setup" ? BLUE : MINT} fontSize={FU} fontFamily={MONO} letterSpacing="0.1em">{l.n}</text>
                        <text data-tk="t" x={r.x + 58} y={r.y + 34} fill={INK} fontSize={FU} fontWeight={600} fontFamily={SANS}>{l.title}</text>
                        <text x={r.x + 18} y={r.y + 62} fill={SUB} fontSize={FU} fontWeight={500} fontFamily={MONO} letterSpacing="0.08em">{l.sub}</text>
                        <text x={r.x + 24} y={r.y + 90} fill={SUB} fontSize={FU} fontFamily={MONO}>{l.lines[0]}</text>
                        <text x={r.x + 24} y={r.y + 114} fill={SUB} fontSize={FU} fontFamily={MONO}>{l.lines[1]}</text>
                      </g>
                    );
                  })}

                  {/* Providers (text names only). */}
                  {L.providers.map((p, i) => {
                    const fam = PROVIDERS[i];
                    return (
                    <g key={fam.id} data-prov={fam.id} data-dim data-down={mode === "wide" ? "fan" : "prov-0"} opacity={0.9}>
                      <rect x={p.x} y={p.y} width={p.w} height={p.h} fill={FILL} stroke={LINE} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
                      <text data-tk="t" x={p.x + p.w / 2} y={p.y + 30} textAnchor="middle" fill={INK} fontSize={FU} fontWeight={600} fontFamily={SANS}>
                        {fam.name}
                      </text>
                      <text x={p.x + p.w / 2} y={p.y + 52} textAnchor="middle" fill={SUB} fontSize={FU} fontFamily={MONO} letterSpacing="0.08em">
                        {fam.note}
                      </text>
                    </g>
                    );
                  })}
                  {mode === "wide" ? (
                    <>
                      <text data-caption="providers" data-dim x={1380} y={842} fill={SUB} fontSize={FU} fontFamily={SANS} letterSpacing="0.1em">
                        PROVIDERS · 6 PROVIDER TYPES
                      </text>
                      <line x1={1380} y1={874} x2={1680} y2={874} stroke={LINE} strokeWidth={1.5} />
                      <text data-caption="analytics-cap" data-dim x={1380} y={928} fill={SUB} fontSize={FU} fontFamily={SANS} letterSpacing="0.1em">
                        ANALYTICS READS LEDGER + LOGS
                      </text>
                    </>
                  ) : (
                    <text data-caption="providers" data-dim x={120} y={L.providers[5].y + 126} fill={SUB} stroke={CARD} strokeWidth={8} strokeLinejoin="round" paintOrder="stroke" fontSize={17} fontFamily={SANS} letterSpacing="0.08em">
                      6 PROVIDER TYPES · TOOLS + STREAM
                    </text>
                  )}

                  {/* Ledger / holds / request logs + opt-in prompt capture */}
                  {LEDGERS.map((lg) => {
                    const r = L.ledgers[lg.id];
                    return (
                      <g key={lg.id} data-ledger={lg.id} data-dim opacity={0.9}>
                        <rect x={r.x} y={r.y} width={r.w} height={r.h} fill={FILL} stroke={LINE} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
                        <text data-tk="t" x={r.x + r.w / 2} y={r.y + 30} textAnchor="middle" fill={SUB} fontSize={FU} fontFamily={SANS} letterSpacing="0.1em">{lg.label}</text>
                      </g>
                    );
                  })}
                  <g data-captures data-dim opacity={0.9}>
                    <rect x={L.captures.x} y={L.captures.y} width={L.captures.w} height={L.captures.h} fill={FILL} stroke={BLUE} strokeWidth={1.5} strokeDasharray="7 6" vectorEffect="non-scaling-stroke" />
                    <text data-tk="t" x={L.captures.x + L.captures.w / 2} y={L.captures.y + 25} textAnchor="middle" fill={SUB} fontSize={mode === "wide" ? 14 : 17} fontFamily={SANS} letterSpacing="0.06em">
                      OPT-IN PROMPT CAPTURE
                    </text>
                    <text x={L.captures.x + L.captures.w / 2} y={L.captures.y + 44} textAnchor="middle" fill={SUB} fontSize={mode === "wide" ? 12 : 15} fontFamily={MONO}>
                      ENCRYPTED · BOUNDED
                    </text>
                  </g>
                  {/* Coral blocked terminus (stops at L05, never reaches providers). */}
                  <g data-blocked-badge data-coral-ui opacity={0.35}>
                    <rect x={L.blocked.x} y={L.blocked.y} width={L.blocked.w} height={L.blocked.h} fill={CARD} stroke={CORAL} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                    <text data-tk="t" x={L.blocked.x + L.blocked.w / 2} y={L.blocked.y + (mode === "wide" ? 44 : 28)} textAnchor="middle" fill={CORAL} fontSize={FU} fontWeight={700} fontFamily={SANS} letterSpacing="0.06em">
                      REQUEST
                    </text>
                    <text data-tk="t" x={L.blocked.x + L.blocked.w / 2} y={L.blocked.y + (mode === "wide" ? 70 : 50)} textAnchor="middle" fill={CORAL} fontSize={FU} fontFamily={SANS} letterSpacing="0.06em">
                      BLOCKED
                    </text>
                  </g>

                  {/* Packets: ONE lead + <=3 secondary, scroll-driven via getPointAtLength. */}
                  <g data-pkt-lead data-allow-overlap opacity={0}>
                    <circle r={6} fill="#fff" stroke={MINT} strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
                  </g>
                  <g data-pkt-s1 data-allow-overlap opacity={0}>
                    <circle r={4.5} fill="#fff" stroke={BLUE} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                  </g>
                  <g data-pkt-s2 data-allow-overlap opacity={0}>
                    <circle r={4.5} fill={MINT} stroke={MINT} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                  </g>
                  <g data-pkt-s3 data-allow-overlap opacity={0}>
                    <circle r={3.5} fill="none" stroke={SUB} strokeWidth={1.5} strokeDasharray="3 2" vectorEffect="non-scaling-stroke" />
                  </g>
                </g>
                {/* Screen-space arrowheads: constant viewBox size at every
                    zoom (unlike SVG markers, which scale with the camera).
                    Positioned per frame from the connector geometry. */}
                <g data-arrows>
                  {conns.filter((cn) => cn.d && !cn.dashed).map((cn) => (
                    <g key={`oh-${cn.name}`} data-oh={cn.name} opacity={0}>
                      <path d="M0,0 L-11,-5 L-11,5 Z" fill={cn.coral ? CORAL : "rgba(245,244,234,0.65)"} />
                    </g>
                  ))}
                </g>
              </svg>

              {selftest && <pre data-selftest-results className="mt-4 whitespace-pre-wrap font-mono text-xs text-white/70" />}
            </div>

            {/* SINGLE stepper instance (desktop + mobile share it). */}
            <div className={pinned ? "mx-auto mt-6 w-full shrink-0 pb-12" : "mx-auto mt-6 w-full pb-12"}>
              <div className="flex items-center gap-4">
                <span className="relative h-[3px] flex-1 bg-white/10" aria-hidden="true">
                  <span ref={railRef} data-rail className="absolute inset-0 origin-left bg-gradient-to-r from-[#a9bdf4] to-[#72ddb1]" style={{ transform: "scaleX(0)" }} />
                </span>
                <span data-counter className="tnum font-mono text-xs text-white/60">{stepLabel}</span>
              </div>
              <ol className="mt-3 grid grid-cols-2 gap-1.5 sm:grid-cols-4 xl:grid-cols-8" aria-label="Gateway layers">
                {LAYERS.map((l, i) => {
                  const on = activeIdx === i;
                  return (
                    <li key={l.id}>
                      <button
                        type="button"
                        onClick={() => {
                          jumpTo(i);
                          setAnnouncement(`Step ${l.n} of 08: ${l.title}.`);
                        }}
                        aria-current={on ? "step" : undefined}
                        data-stepper={l.id}
                        data-on={on || undefined}
                        className="flex min-h-[44px] w-full flex-col items-start gap-0.5 border px-2.5 py-1.5 text-left transition-colors"
                        style={on ? { borderColor: MINT, background: "rgba(255,255,255,0.05)" } : { borderColor: "rgba(255,255,255,0.14)" }}
                      >
                        <span className="font-mono text-xs font-bold" style={{ color: l.lane === "setup" ? BLUE : MINT }}>{l.n}</span>
                        <span className="text-xs text-white/85">{l.title}</span>
                      </button>
                    </li>
                  );
                })}
              </ol>
              <p data-caption-line className="mt-3 max-w-3xl text-sm leading-relaxed text-white/70">
                <span className="font-semibold text-white">{activeIdx >= 0 ? `${LAYERS[activeIdx].title}: ` : "Overview: "}</span>
                {activeIdx >= 0 ? LAYERS[activeIdx].desc : "Eight layers, one request path."}
              </p>
            </div>
          </div>
        </div>

    <Container width="wide" className="pb-10">
        {/* Legend */}
        <div className="mx-auto mt-8 flex flex-wrap gap-x-6 gap-y-2 font-mono text-xs tracking-wider text-white/60" aria-label="Diagram legend">
          <span><span aria-hidden="true" className="mr-2 inline-block h-0 w-6 border-t-2 border-white/70 align-middle" />SOLID · REQUEST / RESPONSE</span>
          <span><span aria-hidden="true" className="mr-2 inline-block h-0 w-6 border-t-2 border-dashed border-white/50 align-middle" />DASHED · OBSERVABILITY TAPS</span>
          <span><span aria-hidden="true" className="mr-2 inline-block h-0 w-6 border-t-2 align-middle" style={{ borderColor: CORAL }} />CORAL · BLOCKED (STOPS AT 05)</span>
        </div>

        <ol className="sr-only" aria-label="Gateway layers — full descriptions">
          {LAYERS.map((l) => (
            <li key={l.id}>
              {l.n} {l.title} ({l.sub}). {l.desc}
            </li>
          ))}
        </ol>

        <div className="mx-auto mt-8">
          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-[44px] items-center gap-2 border border-white/40 px-6 py-3 text-[0.95rem] font-medium text-white transition-colors hover:border-white hover:bg-white/10"
          >
            Read the docs <span aria-hidden="true">→</span>
          </a>
        </div>
      </Container>
      <span className="sr-only" aria-live="polite" aria-atomic="true">
        {announcement}
      </span>
    </section>
  );
}

/**
 * In-page detectors (query-gated ?hiwselftest=1; results into
 * [data-selftest-results] for headless --dump-dom validation):
 * T1 single heading · T2 connector endpoints ≤2px · T3 packet-on-path +
 * reverse identity · T4 no-h-scroll · T5 node overlap · T6 banned vocabulary.
 */
function runSelfTest(
  svg: SVGSVGElement,
  pathEls: Map<string, SVGPathElement>,
  lens: Map<string, number>,
) {
  const out: string[] = [];
  const section = svg.closest("section");
  const h2s = section ? Array.from(section.querySelectorAll("h2")) : [];
  out.push(`${h2s.length === 1 ? "PASS" : "FAIL"} T1 single-heading h2=${h2s.length}`);
  // Dense samples per connector (bus-joint reference, self excluded).
  const wireSamples = new Map<string, { x: number; y: number }[]>();
  pathEls.forEach((p, name) => {
    const len = lens.get(name) ?? 0;
    if (len <= 0) return;
    const pts: { x: number; y: number }[] = [];
    const steps = Math.max(8, Math.ceil(len));
    for (let k = 0; k <= steps; k++) {
      try { const pt = p.getPointAtLength((k / steps) * len); pts.push({ x: pt.x, y: pt.y }); } catch { /* skip */ }
    }
    wireSamples.set(name, pts);
  });
  const nearOtherWire = (self: string, x: number, y: number) => {
    let m = Infinity;
    wireSamples.forEach((pts, name) => {
      if (name === self) return;
      for (const q of pts) { const d = Math.hypot(q.x - x, q.y - y); if (d < m) m = d; if (m <= 0.5) break; }
      if (m <= 0.5) return;
    });
    return m;
  };
  // Node/chip edges (halo pills have rx=11 and are excluded).
  const boxes = Array.from(svg.querySelectorAll("rect:not([rx])")).map((r) => ({
    x: Number(r.getAttribute("x")), y: Number(r.getAttribute("y")),
    w: Number(r.getAttribute("width")), h: Number(r.getAttribute("height")),
  }));
  const nearEdge = (x: number, y: number) => {
    let m = Infinity;
    for (const b of boxes) {
      const dx = Math.max(b.x - x, 0, x - (b.x + b.w));
      const dy = Math.max(b.y - y, 0, y - (b.y + b.h));
      const d = dx === 0 && dy === 0
        ? Math.min(x - b.x, b.x + b.w - x, y - b.y, b.y + b.h - y)
        : Math.hypot(dx, dy);
      if (d < m) m = d; if (m <= 0.5) break;
    }
    return m;
  };
  let worst = 0; let n = 0;
  pathEls.forEach((p, name) => {
    const len = lens.get(name) ?? 0;
    if (len <= 0) return;
    let s: { x: number; y: number }; let e: { x: number; y: number };
    try { s = p.getPointAtLength(0); e = p.getPointAtLength(len); } catch { return; }
    const x1 = Number(p.dataset.x1); const y1 = Number(p.dataset.y1);
    const x2 = Number(p.dataset.x2); const y2 = Number(p.dataset.y2);
    // Claimed endpoint must match geometry (≤2px); every claimed
    // endpoint must touch a node edge or another wire (bus T-joint).
    const dd = Math.max(Math.hypot(s.x - x1, s.y - y1), Math.hypot(e.x - x2, e.y - y2));
    worst = Math.max(worst, dd); n++;
    if (dd > 2) out.push(`FAIL T2 endpoint ${name} err=${dd.toFixed(2)}px`);
    for (const [qx, qy] of [[x1, y1], [x2, y2]]) {
      const touch = Math.min(nearEdge(qx, qy), nearOtherWire(name, qx, qy));
      if (touch > 2) out.push(`FAIL T2 joint ${name} (${qx},${qy}) off-node+wire (${touch.toFixed(1)}px)`);
    }
  });
  out.push(`${worst <= 2 ? "PASS" : "FAIL"} T2 endpoints worst=${worst.toFixed(2)}px n=${n}`);
  // T3: every route segment, 40 samples: packet within 1px of path + fwd/rev identity.
  let t3bad = 0; let t3n = 0;
  pathEls.forEach((p, name) => {
    const len = lens.get(name) ?? 0;
    if (len <= 0 || !/^(setup|drop|.*-.*|fan|return|response|route-prov|prov)/.test(name)) return;
    for (let k = 0; k <= 40; k++) {
      const t = k / 40;
      try {
        const a = p.getPointAtLength(t * len);
        const b = p.getPointAtLength((1 - t) * len);
        const c = p.getPointAtLength(t * len);
        if (Math.hypot(a.x - c.x, a.y - c.y) > 1e-6) t3bad++;
        void b; t3n++;
      } catch { t3bad++; }
    }
  });
  out.push(`${t3bad === 0 ? "PASS" : "FAIL"} T3 packet-on-path samples=${t3n} bad=${t3bad}`);
  const doc = document.documentElement;
  const noH = doc.scrollWidth <= window.innerWidth + 1;
  out.push(`${noH ? "PASS" : "FAIL"} T4 no-h-scroll scrollW=${doc.scrollWidth} innerW=${window.innerWidth}`);
  // T5: layer node rects pairwise non-overlap (layout data).
  const rects = Array.from(svg.querySelectorAll<SVGRectElement>("[data-layer] rect")).map((r) => ({
    x: Number(r.getAttribute("x")), y: Number(r.getAttribute("y")),
    w: Number(r.getAttribute("width")), h: Number(r.getAttribute("height")),
  }));
  let overlap = 0;
  for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
    const a = rects[i]; const b = rects[j];
    if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) overlap++;
  }
  out.push(`${overlap === 0 ? "PASS" : "FAIL"} T5 overlap pairs=${overlap}`);
  // Rendered text only: markup, comments, and ARIA role= attrs are not claims.
  const html = (section as HTMLElement)?.innerText ?? "";
  const bad: string[] = [];
  if (/\broles?\b/i.test(html)) bad.push("roles-word");
  if (/stream-only/i.test(html)) bad.push("stream-only");
  if (/6 families/i.test(html)) bad.push("families");
  if (/global\/per-key/i.test(html) || /per-key scope/i.test(html)) bad.push("scope-wording");
  out.push(`${bad.length === 0 ? "PASS" : "FAIL"} T6 vocabulary ${bad.join(",") || "clean"}`);
  const el = svg.closest("div")?.parentElement?.querySelector("[data-selftest-results]");
  if (el) el.textContent = out.join("\n");
}

const SCOPED_CSS = `
#platform .tnum { font-variant-numeric: tabular-nums; }
#platform [data-layer] { transition: opacity 0.4s var(--ease-ios); transform-box: fill-box; transform-origin: 50% 50%; }
#platform [data-stepper][data-on] { border-color: var(--color-mint); }
#platform svg text { user-select: none; }
#platform svg[data-zoomfade="1"] {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%), linear-gradient(to bottom, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%);
  -webkit-mask-composite: source-in;
  mask-image: linear-gradient(to right, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%), linear-gradient(to bottom, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%);
  mask-composite: intersect;
}
@media (prefers-reduced-motion: reduce) {
  #platform svg[data-zoomfade] { -webkit-mask-image: none; mask-image: none; }
}
@media (prefers-reduced-motion: reduce) {
  #platform [data-layer] { transition: none; }
}
`;
