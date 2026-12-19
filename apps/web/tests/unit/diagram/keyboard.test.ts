import { describe, expect, it } from "vitest";
import { nextInDirection } from "@/lib/diagram/keyboard";

const boxes = [
  { id: "a", x: 0, y: 0, width: 100, height: 50 },
  { id: "b", x: 200, y: 0, width: 100, height: 50 },
  { id: "c", x: 0, y: 150, width: 100, height: 50 },
  { id: "d", x: 210, y: 160, width: 100, height: 50 },
];

describe("nextInDirection", () => {
  it("moves to the nearest node in the arrow's direction", () => {
    expect(nextInDirection("a", boxes, "right")).toBe("b");
    expect(nextInDirection("a", boxes, "down")).toBe("c");
    expect(nextInDirection("d", boxes, "left")).toBe("c");
    expect(nextInDirection("d", boxes, "up")).toBe("b");
  });
  it("stays put at an edge and starts top-left with no selection", () => {
    expect(nextInDirection("b", boxes, "right")).toBe("b");
    expect(nextInDirection(null, boxes, "down")).toBe("a");
  });
});
