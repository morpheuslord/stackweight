import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Diagram } from "@/components/diagram/Diagram";
import { nestedLayout } from "@/lib/diagram/nested";
import { presentNodes } from "@/lib/diagram/present";
import { toFlow } from "@/lib/diagram/toFlow";
import type { Evaluation } from "@/lib/api/types";
import { baseline, evaluate, evaluation, graph } from "../../fixtures";

const SELECTABLE = new Set<string | undefined>(["resource", "derived", "external"]);

describe("presentNodes", () => {
  const flow = toFlow(graph, new Set(["g:aws/ap-south-1/vpc-0a1f/ap-south-1a"]));
  const laid = nestedLayout(flow.nodes, flow.edges).nodes;
  const present = (costs: Record<string, number>, u = 0.5) =>
    presentNodes(laid, {
      selected: "aws_db_instance.main",
      selectable: SELECTABLE,
      utilisation: () => u,
      costs,
    });

  it("gives every node a size so React Flow never hides it", () => {
    for (const n of present({})) {
      if (n.type === "group") {
        expect(n.width).toBeGreaterThan(0);
        expect(n.height).toBeGreaterThan(0);
      } else {
        expect(n.measured?.width).toBeGreaterThan(0);
        expect(n.measured?.height).toBeGreaterThan(0);
      }
    }
  });

  it("keeps positions and sizes when only the estimate changes", () => {
    const a = present({}, 0.2);
    const b = present({ "aws_instance.api[0]": 120 }, 0.9);
    expect(b.map((n) => [n.id, n.position, n.measured])).toEqual(
      a.map((n) => [n.id, n.position, n.measured]),
    );
  });

  it("sums the estimate into a collapsed chip and names the load at peak", () => {
    const chip = present({ "aws_instance.api[0]": 100, "aws_nat_gateway.main": 33 }).find(
      (n) => n.type === "chip" && n.data.kind === "collapsed",
    );
    expect(chip?.type === "chip" ? chip.data.monthly : null).toBeGreaterThan(0);
    const open = toFlow(graph, new Set());
    const db = presentNodes(nestedLayout(open.nodes, open.edges).nodes, {
      selected: "aws_db_instance.main",
      selectable: SELECTABLE,
      utilisation: () => 0.42,
      costs: {},
    }).find((n) => n.id === "aws_db_instance.main");
    expect(db?.selected).toBe(true);
    expect(db?.ariaLabel).toMatch(/42% at peak$/);
  });
});

describe("Diagram across estimate updates", () => {
  const props = (ev: Evaluation) => ({
    view: graph,
    evaluation: ev,
    lenses: ["load" as const],
    selected: null,
    onSelect: () => undefined,
    onOpen: () => undefined,
    deltas: null,
  });

  const shown = () =>
    [...document.querySelectorAll<HTMLElement>(".react-flow__node-resource")].filter(
      (n) => n.style.visibility !== "hidden",
    );

  it("keeps every resource drawn after the estimate changes", async () => {
    localStorage.clear();
    const { rerender } = render(<Diagram {...props(evaluation)} />);
    await waitFor(() => {
      expect(shown().length).toBeGreaterThan(5);
    });
    const before = shown().map((n) => n.dataset.id);
    for (const users of [40_000, 90_000, 250_000]) {
      const next = evaluate({
        load_inputs: {
          ...baseline.load_inputs,
          drivers: { ...baseline.load_inputs.drivers, users },
        },
      });
      rerender(<Diagram {...props(next)} />);
      await waitFor(() => {
        expect(shown().map((n) => n.dataset.id)).toEqual(before);
      });
    }
    expect(screen.queryByText("Laying out the diagram")).not.toBeInTheDocument();
  });
});
