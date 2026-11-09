import { describe, expect, it } from "vitest";
import { CAPS } from "../ModelForm";
import { CAPS_LIST } from "../ModelDetailDrawer";
import { CAP_FILTERS } from "../ProviderWizardModal";
import { CAPABILITY_CONFIG } from "@/components/ui/CapabilityBadge";

// Backend vocabulary: backend/src/tollms/api/models/schemas.py CAPABILITY_FIELDS.
// Every frontend capability list must match it exactly, or new flags silently
// vanish from filters/forms/badges (no icon fallback is not a substitute).
const BACKEND_FLAGS = [
  "supports_text",
  "supports_vision",
  "supports_audio_input",
  "supports_audio_output",
  "supports_image_generation",
  "supports_video_generation",
  "supports_tool_calling",
  "supports_reasoning",
  "supports_embeddings",
  "supports_streaming",
  "supports_ocr_extraction",
  "supports_text_embeddings",
  "supports_multimodal_embeddings",
  "supports_reranking",
];

describe("capability flag vocabulary parity", () => {
  it("ModelForm CAPS covers every backend flag (edit + filter + register)", () => {
    expect(CAPS.map(([k]) => k)).toEqual(BACKEND_FLAGS);
  });
  it("wizard CAP_FILTERS covers every backend flag", () => {
    expect(CAP_FILTERS.map(([k]) => k)).toEqual(BACKEND_FLAGS);
  });
  it("ModelDetailDrawer CAPS_LIST covers every backend flag", () => {
    expect([...CAPS_LIST]).toEqual(BACKEND_FLAGS);
  });
  it("CapabilityBadge has an icon entry for every backend flag", () => {
    expect(Object.keys(CAPABILITY_CONFIG).sort()).toEqual([...BACKEND_FLAGS].sort());
  });
});
