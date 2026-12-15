"use client";

import { useMemo } from "react";
import type { AIModel } from "@/types";
import { getModelCapabilities, type ModelCapabilities } from "../capabilities";

/** Resolves the selected model in `models` and derives its composer
 *  capabilities (see capabilities.ts). Memoized on model identity so
 *  callers can depend on `caps` without re-deriving on every render.
 *  An unknown/null modelId yields `undefined` model and text-only caps. */
export function useModelCapabilities(
  models: AIModel[],
  modelId: string | null,
): { model: AIModel | undefined; caps: ModelCapabilities } {
  const model = useMemo(() => models.find((m) => m.id === modelId), [models, modelId]);
  const caps = useMemo(() => getModelCapabilities(model), [model]);
  return { model, caps };
}
