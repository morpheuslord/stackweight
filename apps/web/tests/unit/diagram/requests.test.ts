import { beforeAll, describe, expect, it } from "vitest";
import { groupName, spanOf, stepAnswer, stepName, ticks } from "@/lib/diagram/requests";
import { toFlow } from "@/lib/diagram/toFlow";
import { withTraffic } from "@/lib/diagram/traffic";
import { accessLens } from "@/lib/lenses/access";
import { widest } from "@/lib/lenses/types";
import { costSummary } from "@/lib/summary/cost";
import { shopEvaluation, shopGraph } from "@/lib/mocks/shop";
import type { Evaluation, GraphView } from "@/lib/api/types";
import { graph } from "../../fixtures";

let view: GraphView;
let evaluation: Evaluation;
beforeAll(async () => {
  view = await shopGraph();
  evaluation = await shopEvaluation("scn_shop");
});

describe("requests drawing", () => {
  it("marks a time axis at round steps", () => {
    expect(ticks(85).map((t) => t.at)).toEqual([0, 20, 40, 60, 80]);
    expect(ticks(1000).map((t) => t.at)).toEqual([0, 200, 400, 600, 800, 1000]);
    expect(ticks(0)).toEqual([{ at: 0, x: 0 }]);
  });

  it("names steps and groups in plain words", () => {
    const api = ["aws_instance.api[0]", "aws_instance.api[1]", "aws_instance.api[2]"];
    expect(groupName(graph, api)).toBe("api ×3");
    const names = evaluation.load.requests.flatMap((r) => r.steps.map(stepName));
    expect(names).toContain("Work on the CPU");
    expect(names.every((n) => !n.includes("_"))).toBe(true);
  });

  it("draws the engine's page request: 25 ms of work, then a 60 ms wait", () => {
    const page = evaluation.load.requests.find((r) => r.action === "open_page");
    if (!page) throw new Error("no open_page request");
    expect(page.at).toEqual(["vercel_project.web"]);
    expect([page.compute_ms, page.handler_ms, spanOf(page)]).toEqual([25, 85, 85]);
    expect(page.steps.map((s) => [s.starts_ms, s.time_ms])).toEqual([
      [0, 25],
      [25, 60],
    ]);
    expect(page.reply_bytes).toBe(120_000);
  });

  it("answers from the rules for steps between resources, not for CPU work", () => {
    const answers = evaluation.load.requests.flatMap((r) =>
      r.steps.map((s) => ({ kind: s.kind, ...stepAnswer(evaluation.access, r, s) })),
    );
    expect(answers.filter((a) => a.kind === "compute").every((a) => a.answer === null)).toBe(true);
    expect(answers.some((a) => a.answer === "yes")).toBe(true);
  });
});

describe("traffic on the graph", () => {
  it("adds the paths the definitions describe and a node for clients", () => {
    const drawn = withTraffic(view, evaluation.load);
    const pairs = drawn.edges.map((e) => `${e.from} ${e.to}`);
    expect(pairs).toContain("vercel_project.web cloudflare_zone.shop");
    expect(drawn.externals.map((x) => x.label)).toContain("clients");
    expect(new Set(drawn.edges.map((e) => e.id)).size).toBe(drawn.edges.length);
  });

  it("leaves a graph alone that already draws its traffic", () => {
    const bare = { ...evaluation.load, edges: {} };
    expect(withTraffic(view, bare)).toBe(view);
  });

  it("frames platforms by name and skips the global region", () => {
    const { nodes } = toFlow(view, new Set());
    const groups = nodes.flatMap((n) =>
      n.type === "group" ? [`${n.data.kind} ${n.data.key}`] : [],
    );
    expect(groups).toContain("provider cloudflare");
    expect(groups.filter((g) => g === "region global")).toEqual([]);
  });

  it("styles an edge that stands for several links by the busiest unfaded one", () => {
    expect(widest([{ width: 1 }, { width: 3 }, { width: 9, faded: true }])).toEqual({ width: 3 });
    expect(widest([])).toEqual({});
  });
});

describe("access lens", () => {
  it("tells a Cloudflare-only balancer from what anyone can reach", () => {
    const { nodes } = accessLens(evaluation, view);
    expect(nodes["aws_lb.api"]?.reach?.level).toBe("cloudflare");
    expect(nodes["vercel_project.web"]?.reach?.level).toBe("internet");
  });
});

describe("traffic between platforms", () => {
  it("sums what each direction moves and costs, by the platform's name", () => {
    const section = costSummary(view, evaluation).sections.find((s) =>
      s.title.startsWith("Data between platforms"),
    );
    const lines =
      section?.points.map((p) =>
        p.text.map((t) => (typeof t === "string" ? t : t.text)).join(""),
      ) ?? [];
    expect(section?.title).toBe("Data between platforms, $40.20 a month");
    expect(lines).toContain("AWS to Cloudflare: 243 GB a month, $24.78.");
    expect(lines).toContain("MongoDB Atlas to AWS: 183 GB a month, $13.04.");
  });
});
