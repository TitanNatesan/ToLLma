"use client";

import { useContext, useState, type ReactNode } from "react";
import type { VisualSceneApi, VisualStep } from "./visual-types";
import { VisualScrollContext } from "./scroll-sync";

export interface VisualFrameProps {
  /** Short section name, used for the step group's accessible label. */
  title: string;
  /** One-sentence figure description for screen readers. */
  description: string;
  steps: readonly VisualStep[];
  renderScene: (api: VisualSceneApi) => ReactNode;
}

/**
 * Shared shell for the three What We Do visuals: readout pill, Hairline scene
 * slot, native step buttons with aria-pressed, and a live region that only
 * announces explicit step clicks (never pointer hover). The SVG is the
 * pointer enhancement; the buttons are the complete keyboard path.
 */
export function VisualFrame({
  title,
  description,
  steps,
  renderScene,
}: VisualFrameProps) {
  const first = steps[0];
  const scrollSync = useContext(VisualScrollContext);
  const scrollStep = scrollSync?.stepByTitle[title];
  const [localSelected, setLocalSelected] = useState(first.id);
  // Explicit clicks override the scroll state only until the pin advances
  // to its next step (token changes), then scroll progression resumes.
  const [manual, setManual] = useState<{ token: number; stepId: string } | null>(
    null,
  );
  const selected =
    scrollSync && scrollStep
      ? manual && manual.token === scrollSync.token
        ? manual.stepId
        : scrollStep
      : localSelected;
  const [hovered, setHovered] = useState<{ part: string; readout: string } | null>(
    null,
  );
  const [announcement, setAnnouncement] = useState("");

  const selectedStep = steps.find((step) => step.id === selected) ?? first;
  const active = hovered?.part ?? selected;
  const readout = hovered?.readout ?? selectedStep.readout;

  const select = (stepId: string) => {
    const step = steps.find((s) => s.id === stepId);
    if (!step) return;
    setLocalSelected(step.id);
    if (scrollSync) setManual({ token: scrollSync.token, stepId: step.id });
    setHovered(null);
    setAnnouncement(`${step.readout}: ${step.description}`);
  };

  const hover = (part: string, readoutOverride?: string) => {
    const step = steps.find((s) => s.id === part);
    setHovered({ part, readout: readoutOverride ?? step?.readout ?? part });
  };

  const unhover = (part: string) => {
    setHovered((current) => (current?.part === part ? null : current));
  };

  return (
    <figure className="ww-figure" data-ww-figure={title.toLowerCase()}>
      <div className="ww-head">
        <span className="ww-readout" data-ww-readout>
          {readout}
        </span>
      </div>

      <div className="ww-stage">
        {renderScene({ active, selected, select, hover, unhover })}
      </div>

      <div className="ww-steps" role="group" aria-label={`${title} steps`}>
        {steps.map((step) => (
          <button
            key={step.id}
            type="button"
            className="ww-step"
            data-ww-step={step.id}
            aria-pressed={selected === step.id}
            onClick={() => select(step.id)}
          >
            {step.label}
          </button>
        ))}
      </div>

      <figcaption className="sr-only">{description}</figcaption>
      <span role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {announcement}
      </span>
    </figure>
  );
}
