import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CoverageScreen } from "@/components/coverage/CoverageScreen";
import { Workspace } from "@/components/workspace/Workspace";
import { api } from "@/lib/api/source";
import type { GraphView, LeftOut } from "@/lib/api/types";
import { scalingProjects } from "@/lib/mocks/scaling";
import { evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

vi.mock("@/components/charts/EChart", () => ({
  EChart: ({ title }: { title: string }) => <figure aria-label={title} />,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

afterEach(() => {
  vi.restoreAllMocks();
});

const EMPTY: GraphView = { ...graph, resources: [], edges: [], externals: [], security_groups: [] };
const NOT_READ: LeftOut = {
  what: "part of main.tf",
  count: 1,
  reason: "could not parse file: unexpected input at line 1, column 1",
  file: "main.tf",
  line: 1,
};

/** The server's answers for a scan with these resources, nothing to pay, and this left out. */
function answers(view: GraphView, left_out: LeftOut[]) {
  const { estimate, load } = evaluation;
  vi.spyOn(api, "graph").mockResolvedValue(view);
  vi.spyOn(api, "evaluate").mockResolvedValue({
    ...evaluation,
    estimate: {
      ...estimate,
      total_monthly: 0,
      range: { low: 0, high: 0 },
      line_items: [],
      hidden: [],
      unpriced_notes: [],
      alternatives: [],
      resources: Object.fromEntries(
        view.resources.map((r) => [r.address, { state: "free", monthly: 0, reason: null }]),
      ),
      coverage: {
        ...estimate.coverage,
        priced: 0,
        priced_with_assumptions: 0,
        free: view.resources.length,
        unpriced: 0,
        total: view.resources.length,
        score: left_out.length ? 0 : 1,
        left_out,
      },
    },
    load: { ...load, hops: [], resources: {}, bottlenecks: [], edges: {} },
  });
}

const show = (scan: string) =>
  renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId={scan} />);
const LONG = { timeout: 5000 };

describe("a scan whose files could not be read", () => {
  it("has an unknown price, and the reason where the map would be", async () => {
    answers(EMPTY, [NOT_READ]);
    const latest = (await api.project("atlas-team", "dating-app")).latest_scan?.id ?? "";
    show(latest);
    const why = await screen.findByRole("region", { name: "Diagram" }, LONG);
    expect(within(why).getByText("Nothing in these files could be read")).toBeInTheDocument();
    expect(why).toHaveTextContent("Could not parse file: unexpected input at line 1, column 1");
    expect(why).toHaveTextContent("main.tf");
    expect(within(why).getByRole("link", { name: /Coverage/ })).toHaveAttribute(
      "href",
      "/atlas-team/p/dating-app/coverage",
    );
    expect(within(why).queryByRole("region", { name: /Infrastructure diagram/ })).toBeNull();
    const total = screen.getByTestId("monthly-total");
    expect(total).toHaveTextContent(/^Unknown$/);
    expect(document.body).not.toHaveTextContent("$0");
  });

  it("opens its own coverage list when it is not the newest scan", async () => {
    answers(EMPTY, [NOT_READ]);
    show("scan_12");
    const why = await screen.findByRole("region", { name: "Diagram" }, LONG);
    expect(within(why).queryByRole("link")).toBeNull();
    expect(within(why).getByRole("button", { name: /coverage/i })).toBeInTheDocument();
  });

  it("is unknown on the Coverage page too", async () => {
    answers(EMPTY, [NOT_READ]);
    renderWithClient(<CoverageScreen org="atlas-team" slug="dating-app" />);
    const effect = await screen.findByRole("region", { name: /see its effect/ }, LONG);
    await waitFor(() => {
      expect(effect).toHaveTextContent(/Monthly\s*Unknown/);
    });
    expect(effect).not.toHaveTextContent("$0");
  });
});

it("still says $0 for a stack that was read and is free", async () => {
  const free = graph.resources.filter((r) => r.free);
  expect(free.length).toBeGreaterThan(0);
  answers({ ...EMPTY, resources: free }, []);
  show("scan_14");
  await waitFor(() => {
    expect(screen.getByTestId("monthly-total")).toHaveTextContent(/^\$0\/mo$/);
  }, LONG);
  expect(screen.queryByText(/could be read/)).toBeNull();
  expect(await screen.findByRole("region", { name: /^Infrastructure diagram/ })).toBeVisible();
});

describe("the number of resources at the foot", () => {
  it("is the one in the page's head, and tells what was worked out apart", async () => {
    const project = scalingProjects.find((p) => p.slug === "scaling-shop");
    const head = project?.latest_scan?.resource_count;
    renderWithClient(
      <Workspace org="atlas-team" slug="scaling-shop" scanId={project?.latest_scan?.id ?? ""} />,
    );
    const foot = await screen.findByRole("contentinfo", {}, LONG);
    expect(foot).toHaveTextContent(`${String(head)} resources, 2 more worked out`);
  });

  it("says nothing of worked-out parts where there are none", async () => {
    const own = graph.resources.filter((r) => !r.derived);
    vi.spyOn(api, "graph").mockResolvedValue({ ...graph, resources: own });
    show("scan_14");
    const foot = await screen.findByRole("contentinfo", {}, LONG);
    expect(foot).toHaveTextContent(`${String(own.length)} resources`);
    expect(foot).not.toHaveTextContent("worked out");
  });
});
