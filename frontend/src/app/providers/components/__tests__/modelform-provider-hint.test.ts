import { describe, expect, it } from "vitest";
import { repositoryHintForProviderType } from "../ModelForm";

describe("repositoryHintForProviderType", () => {
  it("maps each gateway provider_type to its repository slug", () => {
    expect(repositoryHintForProviderType("OPENAI")).toBe("openai");
    expect(repositoryHintForProviderType("ANTHROPIC_MESSAGES")).toBe("anthropic");
    expect(repositoryHintForProviderType("GEMINI")).toBe("gemini");
    expect(repositoryHintForProviderType("VERTEX_AI")).toBe("vertex_ai");
    expect(repositoryHintForProviderType("BEDROCK_CONVERSE")).toBe("bedrock");
  });

  it("leaves unhinted calls untouched (CUSTOM/unknown/absent -> undefined)", () => {
    expect(repositoryHintForProviderType("CUSTOM")).toBeUndefined();
    expect(repositoryHintForProviderType("something-else")).toBeUndefined();
    expect(repositoryHintForProviderType(null)).toBeUndefined();
    expect(repositoryHintForProviderType(undefined)).toBeUndefined();
    expect(repositoryHintForProviderType("")).toBeUndefined();
  });
});
