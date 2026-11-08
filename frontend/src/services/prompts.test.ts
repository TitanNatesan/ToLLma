import { describe, expect, it } from "vitest";
import { ApiError } from "@/services/api";
import {
  extractVariables,
  findMissingVariables,
  isPromptUnavailable,
  requiredSchemaVars,
} from "./prompts";

describe("extractVariables", () => {
  it("collects {{placeholders}} across texts, unique and order-stable", () => {
    expect(extractVariables("Hello {{name}}", "Hi {{name}}, {{ticket}}!")).toEqual([
      "name",
      "ticket",
    ]);
  });

  it("tolerates whitespace, dotted paths, and nullish inputs", () => {
    expect(extractVariables("{{ user.name }} and {{ ticket_id }}", null, undefined)).toEqual([
      "user.name",
      "ticket_id",
    ]);
  });

  it("ignores single braces and empty placeholders", () => {
    expect(extractVariables("{not-a-var} {{}} {{ }}")).toEqual([]);
  });
});

describe("findMissingVariables", () => {
  it("flags placeholders with no non-empty value", () => {
    expect(findMissingVariables(["a", "b", "c"], { a: "x", b: "  " })).toEqual(["b", "c"]);
  });
});

describe("requiredSchemaVars", () => {
  it("returns required entries and tolerates absent shapes", () => {
    expect(requiredSchemaVars({ required: ["a", 1, "b"] })).toEqual(["a", "b"]);
    expect(requiredSchemaVars(null)).toEqual([]);
    expect(requiredSchemaVars({})).toEqual([]);
  });
});

describe("isPromptUnavailable", () => {
  it("is true for 404s and false otherwise", () => {
    const notFound = new ApiError(404, "Not Found", null, "GET /api/v1/prompts -> 404");
    const bad = new ApiError(422, "Unprocessable", null, "nope");
    expect(isPromptUnavailable(notFound)).toBe(true);
    expect(isPromptUnavailable(bad)).toBe(false);
    expect(isPromptUnavailable(new Error("boom"))).toBe(false);
  });
});
