import type { VisualStep } from "./visual-types";
import {
  OBSERVABILITY_STEPS,
  POLICY_STEPS,
  SECURITY_STEPS,
} from "./visual-data";

/** Ordered visual sequence driven by the What We Do scroll pin. */
export const WW_VISUALS: readonly {
  title: string;
  steps: readonly VisualStep[];
}[] = [
  { title: "Secure", steps: SECURITY_STEPS },
  { title: "Govern", steps: POLICY_STEPS },
  { title: "Observe", steps: OBSERVABILITY_STEPS },
];

export const WW_TOTAL_STEPS = WW_VISUALS.reduce(
  (total, visual) => total + visual.steps.length,
  0,
);

export interface WwScrollState {
  token: number;
  activeIndex: number;
  stepByTitle: Record<string, string>;
}

/**
 * Pure progress -> state mapping: the active card steps through its own
 * steps while earlier cards rest on their last step and later cards wait on
 * their first, so scrolling back restores every card deterministically.
 */
export function wwScrollState(step: number): WwScrollState {
  const clamped = Math.min(WW_TOTAL_STEPS - 1, Math.max(0, step));
  let start = 0;
  let activeIndex = 0;
  for (let i = 0; i < WW_VISUALS.length; i++) {
    const length = WW_VISUALS[i].steps.length;
    if (clamped >= start + length) {
      start += length;
      continue;
    }
    activeIndex = i;
    break;
  }

  const stepByTitle: Record<string, string> = {};
  let cursor = 0;
  WW_VISUALS.forEach((visual, i) => {
    const last = visual.steps.length - 1;
    const local =
      i < activeIndex ? last : i === activeIndex ? clamped - cursor : 0;
    stepByTitle[visual.title] = visual.steps[local].id;
    cursor += visual.steps.length;
  });

  return { token: clamped, activeIndex, stepByTitle };
}
