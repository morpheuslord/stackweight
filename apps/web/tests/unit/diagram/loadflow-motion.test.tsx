import { screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LoadFlowCanvas } from "@/components/diagram/loadflow/LoadFlowCanvas";
import { emptyLoad } from "@/lib/api/load-adapter";
import type { LoadResult } from "@/lib/api/types";
import { buildLoadFlow } from "@/lib/diagram/loadflow";
import { evaluation, graph } from "../../fixtures";
import { renderWithClient } from "../../render";

const show = (load: LoadResult) =>
  renderWithClient(
    <LoadFlowCanvas
      model={buildLoadFlow(graph, load)}
      view={graph}
      peakFactor={1}
      parts={new Map()}
      play={null}
      selected={null}
      onSelect={() => undefined}
      onOpen={() => undefined}
    />,
  );

/** The other tests ask for reduced motion, and then GSAP never runs. */
const asked = Object.getOwnPropertyDescriptor(window, "matchMedia") ?? {};
beforeEach(() => {
  const answer = {
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  };
  Object.defineProperty(window, "matchMedia", { configurable: true, value: () => answer });
});
afterEach(() => {
  Object.defineProperty(window, "matchMedia", asked);
  vi.restoreAllMocks();
});

it("asks GSAP for no flow marks where none are drawn", () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  show(emptyLoad(1));
  expect(screen.getByText("No traffic to draw yet")).toBeInTheDocument();
  // With traffic there are still no marks until a driver is traced.
  show(evaluation.load);
  expect(warn.mock.calls.flat().join(" ")).not.toMatch(/GSAP target/);
});
