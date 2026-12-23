"use client";

import { createContext } from "react";

export interface VisualScrollSync {
  /** Increases whenever the pinned scroll advances to another step. */
  token: number;
  /** Step each visual should show for the current scroll step. */
  stepByTitle: Readonly<Record<string, string>>;
}

/** Null outside the desktop pinned scroll stage (fallback/local state). */
export const VisualScrollContext = createContext<VisualScrollSync | null>(null);
