import { describe, expect, it } from "vitest";
import type { Bottleneck, ClassSuggestion, Evaluation } from "@/lib/api/types";
import { bottleneckSummary, remedy, saturates, suggestionText } from "@/lib/summary/bottlenecks";
import { costSummary } from "@/lib/summary/cost";
import { divisionSummary } from "@/lib/summary/division";
import { closeness, loadSummary } from "@/lib/summary/load";
import {
  attributeName,
  clause,
  dimensionName,
  kindOf,
  limitReason,
  valueText,
} from "@/lib/summary/names";
import { plain, resourceSummary, summaryFor, type Summary } from "@/lib/summary";
import { loadLens } from "@/lib/lenses/load";
import { LENS_ORDER } from "@/lib/lenses/types";
import { evaluation, graph } from "../../fixtures";

/** Every sentence of a summary, as plain strings. */
const all = (s: Summary) => [
  plain(s.lead),
  ...s.sections.flatMap((sec) => [sec.title, ...sec.points.map((p) => plain(p.text))]),
];
const section = (s: Summary, title: RegExp) =>
  s.sections.find((x) => title.test(x.title))?.points.map((p) => plain(p.text)) ?? [];

describe("names", () => {
  it("names resource kinds the way people do", () => {
    expect(kindOf("aws_db_instance")).toBe("database");
    expect(kindOf("aws_lb")).toBe("load balancer");
    expect(kindOf("aws_instance", true)).toBe("servers");
    expect(kindOf("google_sql_database_instance")).toBe("database");
    expect(kindOf("aws_made_up_thing")).toBe("made up thing resource");
  });

  it("reads dimensions, attributes and values as words", () => {
    expect(dimensionName("writes/s")).toBe("writes per second");
    expect(dimensionName("connections")).toBe("connections");
    expect(dimensionName("api_request_per_s")).toBe("requests per second");
    expect(dimensionName("cpu_ms_per_s")).toBe("CPU time");
    expect(dimensionName("network_bps")).toBe("network traffic");
    expect(dimensionName("custom:thing_per_s")).toBe("thing per second");
    expect(attributeName("multi_az")).toBe("Multi AZ");
    expect(attributeName("kms_key_id")).toBe("KMS key ID");
    expect(valueText(true)).toBe("Yes");
    expect(valueText(null)).toBe("not set");
    expect(valueText(["a", "b"])).toBe("a, b");
    expect(valueText([{ size: 1 }])).toBe("1 entry");
    expect(valueText({ Name: "api", env: "prod" })).toBe("Name: api, env: prod");
    expect(valueText([{ a: 1 }, { a: 2 }])).toBe("2 entries");
  });

  it("says why a limit is not known without the engine's own words", () => {
    const why = (reason: string) => limitReason("aws_instance", `not assessable: ${reason}`);
    expect(why("no benchmark for aws_instance on db_read_per_s")).toBe(
      "There is no published limit for reads a second of a server",
    );
    expect(limitReason("aws_api_gateway_rest_api", "no benchmark for x on memory_mb")).toBe(
      "There is no published limit for memory of an api gateway rest api resource",
    );
    expect(why("no benchmarks for the custom dimension custom:thing_per_s")).toBe(
      "There is no known limit for thing a second",
    );
    expect(why("benchmark aws.ec2.cpu: no instance specification for this resource")).toBe(
      "The size of its machine is not known, so its limit is not either",
    );
    expect(why("benchmark aws.x: instance_type not set")).toBe(
      "The code does not give the values its limit depends on",
    );
    expect(why("a job works through its queue at its own speed, whatever the load")).toBe(
      "A job works through its queue at its own speed, whatever the load",
    );
  });

  it("lower-cases a server sentence after a colon, but not a name", () => {
    expect(clause("Needs a usage figure.")).toBe("needs a usage figure");
    expect(clause("Stackweight does not price this.")).toBe("Stackweight does not price this");
    expect(clause("EBS volumes are priced inside.")).toBe("EBS volumes are priced inside");
  });
});

describe("every summary", () => {
  it("names resources by their diagram names, never by raw address", () => {
    for (const lens of LENS_ORDER) {
      for (const line of all(summaryFor(lens, graph, evaluation)))
        expect(line, `${lens}: ${line}`).not.toMatch(/aws_[a-z_]+\./);
    }
  });

  it("is deterministic", () => {
    for (const lens of LENS_ORDER)
      expect(summaryFor(lens, graph, evaluation)).toEqual(summaryFor(lens, graph, evaluation));
  });

  it("keeps the raw figures for the expander", () => {
    for (const lens of LENS_ORDER) {
      const d = summaryFor(lens, graph, evaluation).details[0];
      expect(d?.rows.length).toBeGreaterThan(0);
      expect(d?.rows.every((r) => r.length === d.headers.length)).toBe(true);
    }
  });
});

describe("loadSummary", () => {
  const s = loadSummary(graph, evaluation);

  it("leads with the traffic at peak and on average", () => {
    expect(plain(s.lead)).toBe(
      "At peak (2× the average) about 4,000 requests a second enter the stack, 2,000 a second on average.",
    );
  });

  it("says where each driver's traffic comes in", () => {
    expect(section(s, /comes in/)).toEqual([
      "images per user: 2,000 a second at peak, coming in through cdn (CDN) and alb (load balancer).",
      "messages per user: 2,000 a second at peak, coming in through alb (load balancer).",
    ]);
  });

  it("ranks the busiest parts and marks how close each is", () => {
    const busiest = s.sections.find((x) => /Busiest/.test(x.title))?.points ?? [];
    expect(plain(busiest[0]?.text ?? [])).toBe(
      "The database db primary is at 208% of its capacity at peak (writes per second), over its capacity.",
    );
    expect(busiest[0]?.tone).toBe("error");
    expect(busiest[2]?.tone).toBe("warn");
    expect(plain(busiest.at(-1)?.text ?? [])).toMatch(/2 more resources .* less busy/);
  });

  it("lists what carries traffic but has no capacity figure, with the reason", () => {
    expect(section(s, /No capacity/)[0]).toBe(
      "The load balancer alb handles about 3,000 a second at peak, 15% of the stack's traffic. Scales with load; billed per LCU, no fixed capacity.",
    );
  });

  describe("a load balancer the server knows no limit of", () => {
    /** The load balancer with the server's own words for each limit it looked up. */
    const withLimits = (dims: { dimension: string; utilisation: number | null }[]): Evaluation => {
      const lb = evaluation.load.resources["aws_lb.public"];
      const [some] = lb?.dimensions ?? [];
      if (!lb || !some) throw new Error("the fixture has a load balancer");
      const uses = dims.flatMap((d) => (d.utilisation === null ? [] : [d.utilisation]));
      return {
        ...evaluation,
        load: {
          ...evaluation.load,
          resources: {
            [lb.address]: {
              ...lb,
              peak_utilisation: uses.length ? Math.max(...uses) : null,
              dimensions: dims.map((d) => ({
                ...some,
                ...d,
                reason:
                  d.utilisation === null
                    ? `not assessable: no benchmark for aws_lb on ${d.dimension}`
                    : null,
              })),
            },
          },
        },
      };
    };
    const internal = /aws_lb|_per_s|assessable|benchmark/;

    it("says so in plain words, with the share of the traffic the map shows", () => {
      const e = withLimits([
        { dimension: "api_request_per_s", utilisation: null },
        { dimension: "network_bps", utilisation: null },
      ]);
      expect(section(loadSummary(graph, e), /No capacity/)).toEqual([
        "The load balancer alb handles about 3,000 a second at peak, 15% of the stack's traffic. There is no published limit for requests a second of a load balancer.",
      ]);
      const bar = loadLens(e, graph).nodes["aws_lb.public"]?.bar;
      expect(bar).toMatchObject({ share: true, label: "15% · 1,500/s" });
      const one = resourceSummary(graph, e, "aws_lb.public").map(plain).join(" ");
      expect(one).toMatch(/not known: there is no published limit for requests a second of a/);
      expect([...all(loadSummary(graph, e)), one].join(" ")).not.toMatch(internal);
    });

    it("names the limit the map has a figure for", () => {
      const e = withLimits([
        { dimension: "api_request_per_s", utilisation: null },
        { dimension: "network_bps", utilisation: 0.13 },
      ]);
      const summary = loadSummary(graph, e);
      expect(section(summary, /Busiest/)).toEqual([
        "The load balancer alb runs at 13% of its capacity at peak (network traffic), has room to spare.",
      ]);
      expect(section(summary, /No capacity/)).toEqual([]);
      expect(loadLens(e, graph).nodes["aws_lb.public"]?.bar?.label).toBe("13%");
      expect(all(summary).join(" ")).not.toMatch(internal);
    });
  });

  it("says so when no traffic reaches the stack", () => {
    const empty: Evaluation = {
      ...evaluation,
      load: { ...evaluation.load, hops: [], resources: {} },
    };
    expect(plain(loadSummary(graph, empty).lead)).toMatch(/^No traffic reaches this stack yet/);
  });

  it("puts each utilisation in words", () => {
    expect([0.3, 0.7, 0.95, 1.4].map(closeness)).toEqual([
      "has room to spare",
      "getting close to its limit",
      "at its limit",
      "over its capacity",
    ]);
  });
});

describe("costSummary", () => {
  const s = costSummary(graph, evaluation);

  it("leads with the total, the range and what is missing", () => {
    expect(plain(s.lead)).toBe(
      "At least $897 a month, between $738 and $1,163 depending on usage. That is after $3 of free allowances. 2 resources have no price yet, so the real total is higher.",
    );
  });

  it("says which part rests on usage nobody gave, and what has a price in part", () => {
    const found: Evaluation = {
      ...evaluation,
      estimate: {
        ...evaluation.estimate,
        worked_out: { total: 14, low: 6, high: 183 },
        coverage: { ...evaluation.estimate.coverage, unpriced: 0, partly_priced: 1 },
      },
    };
    const lead = plain(costSummary(graph, found).lead);
    expect(lead).toMatch(/^At least \$897 a month/);
    expect(lead).toContain(
      "$14 of it rests on usage that nobody gave, worked out from the stack: between $6 and $183.",
    );
    expect(lead).toContain("1 resource has a charge without a price.");
  });

  it("never shows a partial sum as the cost when nothing is priced", () => {
    const none: Evaluation = {
      ...evaluation,
      estimate: { ...evaluation.estimate, total_monthly: 0 },
    };
    expect(plain(costSummary(graph, none).lead)).toMatch(/^The monthly cost is unknown/);
  });

  it("says that the cost is unknown when the files could not be read", () => {
    const { coverage } = evaluation.estimate;
    const unread = {
      what: "part of main.tf",
      count: 1,
      reason: "could not parse file",
      file: "main.tf",
      line: 1,
    };
    const nothing: Evaluation = {
      ...evaluation,
      estimate: {
        ...evaluation.estimate,
        total_monthly: 0,
        coverage: { ...coverage, unpriced: 0, left_out: [unread] },
      },
    };
    expect(plain(costSummary(graph, nothing).lead)).toBe(
      "The monthly cost is unknown: nothing is priced yet. The code asks for more that is not in the total: part of main.tf.",
    );
  });

  it("lists the biggest items with their share", () => {
    expect(section(s, /Biggest/)[0]).toBe("cdn (CDN): $325 a month, 36% of the total.");
    expect(section(s, /Biggest/).at(-1)).toBe("The other 7 resources add $218 a month.");
  });

  it("lists the costs that are easy to miss", () => {
    const hidden = s.sections.find((x) => /easy to miss/.test(x.title));
    expect(hidden?.title).toBe("Costs that are easy to miss, $133 a month");
    expect(section(s, /easy to miss/)[0]).toBe(
      "NAT data processing: $62 a month (Push calls through nat-a).",
    );
    expect(section(s, /easy to miss/).at(-1)).toMatch(/already counted inside/);
  });

  it("names each free allowance taken off the total", () => {
    const free = s.sections.find((x) => /Free allowances/.test(x.title));
    expect(free?.title).toBe("Free allowances, $3 a month off");
    expect(section(s, /Free allowances/)[0]).toBe(
      "AWS free allowance: CloudWatch Logs 5 GB ingested: $2.50 off.",
    );
    expect(section(s, /Free allowances/).at(-1)).toMatch(/project settings/);
  });

  it("says when volume tiers ran on several line items together", () => {
    expect(s.sections.some((x) => x.title === "Volume tiers")).toBe(false);
    const items = evaluation.estimate.line_items.map((i, n) =>
      n < 2 ? { ...i, tier_pool: { quantity: 12000, lines: 2 } } : i,
    );
    const pooled: Evaluation = {
      ...evaluation,
      estimate: { ...evaluation.estimate, line_items: items },
    };
    expect(section(costSummary(graph, pooled), /Volume tiers/)[0]).toMatch(
      /^2 line items share volume tiers/,
    );
  });

  it("says which month and where the users are, and offers cheaper ways to pay", () => {
    expect(section(s, /assumes/)).toEqual([
      "Month 1 of the stack: stored data is what it holds at the start plus half a month of growth, the month's average. Later months cost more where data is kept.",
      "Users: 80% in India, 12% in the United States and 8% in Europe. The CDN prices each place at its own rates.",
    ]);
    const later: Evaluation = {
      ...evaluation,
      estimate: {
        ...evaluation.estimate,
        month: 12,
        viewers: null,
        alternatives: [
          {
            id: "aws.cloudfront_flat_rate.business",
            address: "aws_cloudfront_distribution.media",
            title: "CloudFront Business flat-rate plan",
            monthly: 200,
            replaces: 325,
            saving: 125,
            explanation: "A fixed price.",
            reference: "https://aws.amazon.com/cloudfront/pricing/",
          },
        ],
      },
    };
    const t = costSummary(graph, later);
    expect(section(t, /assumes/)[0]).toMatch(
      /^Month 12 of the stack: .* up to the middle of the month/,
    );
    expect(section(t, /assumes/)[1]).toMatch(/near the stack's region/);
    expect(t.sections.find((x) => /Cheaper/.test(x.title))?.title).toBe(
      "Cheaper ways to pay, up to $125 a month less",
    );
    expect(section(t, /Cheaper/)[0]).toBe(
      "CloudFront Business flat-rate plan for cdn (CDN): $200 a month instead of $325, saving $125. A fixed price. Not in the total above.",
    );
  });

  it("says why each unpriced item has no price, from the API's reasons", () => {
    expect(section(s, /Not priced/)).toEqual([
      "waf (web firewall): Stackweight does not price this kind of resource yet.",
      "logs (log group): a value it depends on has no value in the code, such as a variable without a default.",
      "db primary (database): needs a usage figure to be priced: backup stored bytes.",
    ]);
  });

  it("groups resources that share a reason", () => {
    const two: Evaluation = {
      ...evaluation,
      estimate: {
        ...evaluation.estimate,
        unpriced_notes: [
          {
            address: "aws_lb.public",
            component_id: "a",
            code: "not_in_catalog",
            message: "Not in the catalog.",
            usage_keys: [],
          },
          {
            address: "aws_nat_gateway.main",
            component_id: "b",
            code: "not_in_catalog",
            message: "Not in the catalog.",
            usage_keys: [],
          },
        ],
      },
    };
    expect(section(costSummary(graph, two), /Not priced/)).toEqual([
      "alb (load balancer) and nat-a (NAT gateway): not in the catalog.",
    ]);
  });
});

describe("bottleneckSummary", () => {
  const s = bottleneckSummary(graph, evaluation);
  const b = (patch: Partial<Bottleneck>): Bottleneck => ({
    rank: 1,
    address: "x",
    dimension: "cpu",
    utilisation: 0.5,
    saturation_scale: 2,
    saturation_driver_value: null,
    ...patch,
  });

  it("leads with what runs out first and when", () => {
    expect(plain(s.lead)).toBe(
      "The database db primary runs out of writes per second first (208% at peak). It is already past its limit: it fills up at 0.48× today's load (about 480 users).",
    );
  });

  it("leaves out a standby that fills with its parent, and names what comes next", () => {
    const next = section(s, /next/);
    expect(next).toHaveLength(3);
    expect(next.join(" ")).not.toMatch(/standby/);
    expect(next[0]).toBe(
      "The server api-1, on requests per second (71% at peak). It fills up when load grows to 1.4× today's (about 1,400 users).",
    );
  });

  it("says what usually helps when there is no class suggestion", () => {
    expect(section(s, /fix|help/)).toEqual([
      "What usually helps: a bigger class, batching writes, or a queue in front to smooth them out.",
    ]);
    expect(remedy("connections")).toMatch(/connection pool/);
    expect(remedy("requests/s")).toMatch(/more instances/);
  });

  it("uses the API's bigger-class suggestion where there is one", () => {
    const suggestion: ClassSuggestion = {
      address: "aws_db_instance.main",
      attribute: "instance_class",
      current_class: "db.t3.medium",
      dimension: "writes/s",
      unit: "writes/s",
      demand_peak: 2500,
      current_capacity: 1200,
      current_util_peak: 2.08,
      current_monthly: 127,
      target: 0.8,
      suggested: {
        instance_class: "db.r6g.large",
        capacity: 4000,
        util_peak: 0.625,
        band: "mid",
        meets_target: true,
        benchmark_id: null,
        monthly: 320,
        delta: 193,
        reason: null,
      },
      options: [],
      reason: null,
    };
    const fix = section(bottleneckSummary(graph, evaluation, suggestion), /fix/);
    expect(fix[0]).toBe(
      "Moving db primary from db.t3.medium to db.r6g.large brings it to 63% at peak, +$193 a month.",
    );
    expect(fix[1]).toMatch(/^Other options: /);
    const none = suggestionText(graph, {
      ...suggestion,
      suggested: null,
      reason: "No benchmark covers the bigger classes.",
    });
    expect(plain(none ?? [])).toBe(
      "No bigger class of db primary fixes it: no benchmark covers the bigger classes.",
    );
  });

  it("phrases each saturation point", () => {
    expect(saturates(b({ saturation_scale: 0.5 }))).toMatch(/^It is already past its limit/);
    expect(saturates(b({ saturation_scale: 3, saturation_driver_value: 3000 }))).toBe(
      "It fills up when load grows to 3× today's (about 3,000 users)",
    );
    expect(saturates(b({ saturation_scale: null }))).toMatch(/within the range of load tried/);
    expect(saturates(b({ utilisation: null }))).toMatch(/no capacity for this at all/);
  });

  it("says when there is nothing to rank", () => {
    const none: Evaluation = { ...evaluation, load: { ...evaluation.load, bottlenecks: [] } };
    expect(plain(bottleneckSummary(graph, none).lead)).toMatch(/^Nothing to rank/);
  });
});

describe("divisionSummary", () => {
  const s = divisionSummary(graph, evaluation);

  it("leads with where most of the cost sits", () => {
    expect(plain(s.lead)).toBe(
      "Most of the cost sits in ap-south-1, Mumbai (64%). By kind of service, the CDN costs the most, $325 a month.",
    );
  });

  it("splits cost and traffic by region, network, subnet, kind and driver", () => {
    expect(section(s, /region/)).toEqual([
      "ap-south-1, Mumbai: $575 a month (64%), 86% of the traffic.",
      "No single region (global): $325 a month (36%), 5% of the traffic.",
    ]);
    expect(section(s, /network/)[0]).toBe("vpc main: $475 a month (53%), 82% of the traffic.");
    expect(section(s, /subnet/)[0]).toBe(
      "private a, az a: $250 a month (28%), 32% of the traffic.",
    );
    expect(section(s, /kind/)).toContain("3 servers: $196 a month (22%), 14% of the traffic.");
    expect(section(s, /kind/)).toContain("1 CDN: $325 a month (36%), 5% of the traffic.");
    expect(section(s, /driver/)[0]).toMatch(/^messages per user: 77% of the operations/);
  });
});

describe("resourceSummary", () => {
  const text = (a: string) => resourceSummary(graph, evaluation, a).map(plain).join(" ");

  it("says what and where a resource is, how busy it gets and what it costs", () => {
    expect(text("aws_db_instance.main")).toBe(
      "A database (RDS, db.t3.medium) in private a, az a. At peak it runs at 208% of its capacity for writes per second, over its capacity. It is the first bottleneck. It is already past its limit: it fills up at 0.48× today's load (about 480 users). It costs at least $127 a month, with some usage assumed. 1 part has no price: needs a usage figure to be priced: backup stored bytes.",
    );
  });

  it("covers derived, free, unpriced and unknown-capacity resources", () => {
    expect(text("aws_db_instance.main#standby")).toMatch(
      /adds it from db primary's settings.*Its cost is counted in db primary\.$/,
    );
    expect(text("aws_vpc.main")).toMatch(/carries no load of its own\. It is free\.$/);
    expect(text("aws_wafv2_web_acl.edge")).toBe(
      "A web firewall (WAF) not tied to one region. No load reaches it in this scenario. Its cost is unknown: Stackweight does not price this kind of resource yet.",
    );
    expect(text("aws_lb.public")).toMatch(
      /How close it is to a limit is not known: scales with load/,
    );
    expect(resourceSummary(graph, evaluation, "ext:users")).toEqual([]);
  });

  it("names the parent as a link", () => {
    const parts = resourceSummary(graph, evaluation, "aws_db_instance.main#standby").flat();
    expect(parts).toContainEqual({ ref: "aws_db_instance.main", text: "db primary" });
  });
});
