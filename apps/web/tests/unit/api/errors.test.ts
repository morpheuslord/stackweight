import { describe, expect, it } from "vitest";
import { ApiError, askAgain } from "@/lib/api/errors";

const answer = (status: number) => new ApiError({ type: "about:blank", title: "No", status });

describe("asking again", () => {
  it("takes a refusal as the answer", () => {
    for (const status of [400, 401, 403, 404, 409, 422])
      expect(askAgain(0, answer(status))).toBe(false);
  });

  it("asks once more after a hiccup, and only once", () => {
    for (const error of [answer(502), answer(429), new TypeError("Failed to fetch")]) {
      expect(askAgain(0, error)).toBe(true);
      expect(askAgain(1, error)).toBe(false);
    }
  });
});
