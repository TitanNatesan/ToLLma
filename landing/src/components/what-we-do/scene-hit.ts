import type { PointerEvent } from "react";
import type { VisualSceneApi } from "./visual-types";

/**
 * Pointer handlers for a static rest-pose hit target (Hairline rule 01:
 * hit areas never move). Touch ignores hover; clicks select the owning step.
 */
export function hitHandlers(
  api: VisualSceneApi,
  part: string,
  opts?: { readout?: string; select?: string },
) {
  return {
    onPointerEnter: (event: PointerEvent<SVGElement>) => {
      if (event.pointerType !== "touch") api.hover(part, opts?.readout);
    },
    onPointerLeave: () => api.unhover(part),
    onClick: () => api.select(opts?.select ?? part),
  };
}
