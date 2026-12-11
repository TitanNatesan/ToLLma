import { describe, expect, it } from "vitest";

import { ApiError } from "@/services/api";
import { apiKeyErrorMessage } from "@/services/apiKeys";

/**
 * FE-11: the api-keys ConfirmDialog wrapper pins the FastAPI `detail`-shape
 * error mapper with the "The action could not be completed." fallback
 * (app/api-keys/components/ConfirmDialog.tsx:46). These pin every
 * apiKeyErrorMessage branch the wrapper can hit that the services suite
 * does not already cover (it covers the 403 status branch only).
 */
const WRAPPER_FALLBACK = "The action could not be completed.";

function wrapperMessage(error: unknown): string {
  return apiKeyErrorMessage(error, WRAPPER_FALLBACK);
}

describe("api-keys ConfirmDialog error mapper", () => {
  it("surfaces a string FastAPI detail verbatim", () => {
    const err = new ApiError(422, "Unprocessable Entity", { detail: "Name already taken." }, "x");
    expect(wrapperMessage(err)).toBe("Name already taken.");
  });

  it("surfaces the first message of a 422 detail array", () => {
    const err = new ApiError(
      422,
      "Unprocessable Entity",
      { detail: [{ loc: ["name"], msg: "Name is required.", type: "missing" }] },
      "x",
    );
    expect(wrapperMessage(err)).toBe("Name is required.");
  });

  it("falls through blank details to the status message", () => {
    const err = new ApiError(404, "Not Found", { detail: "   " }, "x");
    expect(wrapperMessage(err)).toBe("This API key no longer exists.");
  });

  it("maps 500 to the server message", () => {
    const err = new ApiError(500, "Server Error", { detail: null }, "x");
    expect(wrapperMessage(err)).toBe("The server could not complete the request.");
  });

  it("passes plain Error messages through", () => {
    expect(wrapperMessage(new Error("network down"))).toBe("network down");
  });

  it("uses the wrapper fallback for unrecognized throws", () => {
    expect(wrapperMessage(null)).toBe(WRAPPER_FALLBACK);
    expect(wrapperMessage(42)).toBe(WRAPPER_FALLBACK);
  });

  it("passes the ApiError message through when no detail or status matches", () => {
    expect(wrapperMessage(new ApiError(418, "Teapot", null, "short and unique"))).toBe(
      "short and unique",
    );
  });
});
