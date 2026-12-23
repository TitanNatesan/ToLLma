export interface VisualStep {
  /** Stable id shared by the step rail and the scene's pointer hit targets. */
  id: string;
  /** Short mono label on the step button. */
  label: string;
  /** Readout pill text while this step is selected (kept short). */
  readout: string;
  /** Sentence announced through the live region on explicit step clicks. */
  description: string;
}

export interface VisualSceneApi {
  /** Hovered part id, or the selected step id when nothing is hovered. */
  active: string;
  /** Explicitly selected step id (drives aria-pressed). */
  selected: string;
  select: (stepId: string) => void;
  hover: (part: string, readout?: string) => void;
  unhover: (part: string) => void;
}
