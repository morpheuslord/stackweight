/**
 * MOCK FIXTURE. The history of the sample shop: twelve scans on four branches, on three
 * clouds. Every total, chart and comparison is added up from the steps below, so the screens
 * agree with each other the way the server's answers do.
 */
import type { Deployment, Framework, Provider, StepKind } from "../../api/types";

export interface Item {
  label: string;
  address: string;
  type: string;
  provider: Provider;
  deployment: string;
  region: string | null;
  network?: string;
  zone?: string;
  /** A charge without a resource of its own, so it isn't on the diagram. */
  charge?: boolean;
}

const MUMBAI = "ap-south-1";
const VPC = "vpc-0a1f";
const A = "ap-south-1a";
const B = "ap-south-1b";

const aws = (
  label: string,
  address: string,
  place: { region?: string | null; network?: string; zone?: string } = {},
): Item => ({
  label,
  address,
  type: address.split(".")[0] ?? address,
  provider: "aws",
  deployment: "base",
  region: place.region === undefined ? MUMBAI : place.region,
  ...(place.network ? { network: place.network } : {}),
  ...(place.zone ? { zone: place.zone } : {}),
});
const inZone = (zone: string) => ({ network: VPC, zone });

export const ITEMS: Record<string, Item> = {
  cdn: aws("cdn", "aws_cloudfront_distribution.media", { region: null }),
  waf: aws("waf", "aws_wafv2_web_acl.edge", { region: null }),
  alb: aws("alb", "aws_lb.public", { network: VPC }),
  api1: aws("api-1", "aws_instance.api[0]", inZone(A)),
  api2: aws("api-2", "aws_instance.api[1]", inZone(A)),
  api3: aws("api-3", "aws_instance.api[2]", inZone(B)),
  asg: aws("api group", "aws_autoscaling_group.api", { network: VPC }),
  cache: aws("session cache", "aws_elasticache_cluster.sessions", inZone(A)),
  db: aws("db primary", "aws_db_instance.main", inZone(A)),
  nata: aws("nat-a", "aws_nat_gateway.a", inZone(A)),
  ip: aws("nat-a ip", "aws_eip.nat_a", inZone(A)),
  natb: aws("nat-b", "aws_nat_gateway.b", inZone(B)),
  ipb: aws("nat-b ip", "aws_eip.nat_b", inZone(B)),
  search: aws("search", "aws_opensearch_domain.main", inZone(A)),
  replica: aws("search replica", "aws_opensearch_domain.replica", inZone(B)),
  s3: aws("media", "aws_s3_bucket.media"),
  backups: aws("backups", "aws_s3_bucket.backups"),
  queue: aws("events", "aws_sqs_queue.events"),
  logs: aws("logs", "aws_cloudwatch_log_group.app"),
  mail: aws("mail", "aws_ses_domain_identity.main"),
  xz: { ...aws("cross-zone traffic", "traffic.aws.cross_zone"), charge: true },
  resize: {
    label: "photo resizer",
    address: "azurerm_linux_function_app.resizer",
    type: "azurerm_linux_function_app",
    provider: "azure",
    deployment: "photos",
    region: "centralindia",
  },
  thumbs: {
    label: "thumbnails",
    address: "azurerm_cosmosdb_account.thumbs",
    type: "azurerm_cosmosdb_account",
    provider: "azure",
    deployment: "photos",
    region: "centralindia",
  },
  report: { ...aws("nightly report", "aws_lambda_function.report"), deployment: "reports" },
  feed: {
    label: "feed service",
    address: "kubernetes_deployment.feed",
    type: "kubernetes_deployment",
    provider: "gcp",
    deployment: "feed",
    region: "asia-south1",
  },
  xc: {
    ...aws("between clouds", "traffic.between_clouds"),
    deployment: "base",
    charge: true,
  },
};

/** What the first scan held, in dollars a month; null has no price. */
export const BASE: Record<string, number | null> = {
  api1: 61,
  db: 198,
  logs: 68,
  ip: 4,
  search: 40,
  backups: 22,
  queue: 19,
  mail: null,
};

export interface MockStep {
  id: string;
  kind: StepKind;
  item: string;
  d: number | null;
  title: string;
  why: string;
  /** Title of the edit behind a follow step. */
  from?: string;
  /** file:line */
  at?: string;
}

const s = (
  id: string,
  kind: StepKind,
  item: string,
  d: number | null,
  title: string,
  why: string,
  extra: { from?: string; at?: string } = {},
): MockStep => ({ id, kind, item, d, title, why, ...extra });

export interface MockScan {
  n: number;
  line: string;
  by: string;
  userId: string | null;
  via: "agent" | "upload";
  at: string;
  id: string;
  msg: string;
  kind: Framework;
  parents: number[];
  steps: MockStep[];
  coverage: number;
  count: number;
  plus: number;
  mod: number;
  minus: number;
  headline: string;
  live?: boolean;
  events?: string[];
}

const scan = (
  n: number,
  line: string,
  by: string,
  via: "agent" | "upload",
  at: string,
  id: string,
  msg: string,
  parents: number[],
  size: { coverage: number; count: number; plus?: number; mod?: number; minus?: number },
  headline: string,
  steps: MockStep[],
  extra: Partial<MockScan> = {},
): MockScan => ({
  n,
  line,
  by,
  userId: { CJ: "usr_cj", "Asha R": "usr_asha", "Dev K": "usr_dev" }[by] ?? null,
  via,
  at: `2026-12-${at}:00Z`,
  id,
  msg,
  kind: "terraform",
  parents,
  steps,
  coverage: size.coverage,
  count: size.count,
  plus: size.plus ?? 0,
  mod: size.mod ?? 0,
  minus: size.minus ?? 0,
  headline,
  ...extra,
});

export const EVENTS: {
  id: string;
  kind: "load" | "prices" | "update";
  at: string;
  title: string;
  by: string;
  detail: string;
  steps: MockStep[];
}[] = [
  {
    id: "load4",
    kind: "load",
    at: "2026-12-22T11:20:00Z",
    title: "Load definition v4",
    by: "Dev K",
    detail: "images_per_user: 1 to 0.8",
    steps: [
      s("h1", "load", "cdn", -12, "Fewer images delivered", "images_per_user: 1 to 0.8"),
      s("h2", "load", "s3", -9, "Fewer images stored and read", "images_per_user: 1 to 0.8"),
    ],
  },
  {
    id: "pull23",
    kind: "prices",
    at: "2026-12-23T03:00:00Z",
    title: "AWS prices pulled",
    by: "schedule",
    detail: "RDS storage in Mumbai got cheaper",
    steps: [
      s("i1", "price", "db", -3, "RDS storage is cheaper", "AWS lowered gp3 storage in ap-south-1"),
    ],
  },
  {
    id: "sw102",
    kind: "update",
    at: "2026-12-23T22:10:00Z",
    title: "Stackweight 1.0.2",
    by: "update",
    detail: "waf has a price now",
    steps: [
      s(
        "j1",
        "priced",
        "waf",
        11,
        "waf was always there",
        "It had no price before, so the old total left it out",
      ),
    ],
  },
];

export const SCANS: MockScan[] = [
  scan(
    11,
    "main",
    "Dev K",
    "upload",
    "02T11:05",
    "41c0e9a",
    "First import",
    [],
    { coverage: 0.82, count: 22 },
    "The starting point",
    [],
  ),
  scan(
    12,
    "main",
    "Asha R",
    "upload",
    "09T14:20",
    "b7d2f16",
    "Add the network and media",
    [11],
    { coverage: 0.89, count: 36, plus: 14, mod: 1 },
    "Biggest: media +$110, search replica +$107, cdn +$96",
    [
      s(
        "a1",
        "add",
        "nata",
        95,
        "nat-a added",
        "$41 is the hourly charge, the rest is data it processes",
      ),
      s("a2", "add", "natb", 37, "nat-b added", "A second gateway for zone b"),
      s("a3", "add", "ipb", 4, "nat-b ip added", "Public IPv4 address"),
      s("a4", "add", "alb", 53, "alb added", "Hourly charge and capacity units"),
      s("a5", "add", "cdn", 96, "cdn added", "Image delivery to viewers"),
      s("a6", "add", "s3", 110, "media added", "4.1 TB stored, plus requests"),
      s("a7", "add", "replica", 107, "search replica added", "One r6g.large.search node"),
      s("a8", "add", "api2", 61, "api-2 added", "t3.large, on demand"),
      s(
        "a9",
        "follow",
        "xz",
        54,
        "Traffic now crosses zones",
        "alb and api-2 sit in different zones",
        { from: "alb added" },
      ),
      s("a10", "follow", "logs", 11, "More logs", "Two API servers write logs instead of one", {
        from: "api-2 added",
      }),
      s("a11", "add", "waf", null, "waf added", "No price for this rule set yet"),
    ],
  ),
  scan(
    13,
    "main",
    "ci-runner",
    "agent",
    "18T09:00",
    "2f90a3c",
    "Drop the search replica, smaller database",
    [12],
    { coverage: 0.94, count: 31, mod: 1, minus: 5 },
    "search replica removed −$107, db primary smaller −$71",
    [
      s(
        "b1",
        "change",
        "db",
        -71,
        "db primary made smaller",
        "instance_class: db.t3.large to db.t3.medium",
        { at: "modules/data/main.tf:42" },
      ),
      s("b2", "remove", "replica", -107, "search replica removed", "One r6g.large.search node", {
        at: "search.tf:18",
      }),
    ],
  ),
  scan(
    14,
    "main",
    "ci-runner",
    "agent",
    "19T09:00",
    "9ac41d7",
    "Third API server, shorter log retention",
    [13],
    { coverage: 0.94, count: 33, plus: 2, mod: 1 },
    "api-3 +$73, logs −$38",
    [
      s(
        "c1",
        "add",
        "api3",
        73,
        "api-3 added",
        "t3.large in zone b, with its share of cross-zone data",
        { at: "compute.tf:9" },
      ),
      s("c2", "change", "logs", -38, "Logs kept for less time", "retention_in_days: 90 to 14", {
        at: "logs.tf:4",
      }),
    ],
    { live: true },
  ),
  scan(
    15,
    "cheaper-media",
    "Asha R",
    "agent",
    "20T10:12",
    "e05b7f2",
    "Move old images to infrequent access",
    [14],
    { coverage: 0.94, count: 33, mod: 1 },
    "media −$32",
    [
      s(
        "d1",
        "change",
        "s3",
        -32,
        "Old images stored cheaper",
        "New rule: STANDARD_IA after 30 days",
        { at: "media.tf:21" },
      ),
    ],
  ),
  scan(
    16,
    "add-cache",
    "CJ",
    "agent",
    "20T15:40",
    "77ab0c4",
    "Add Redis for sessions",
    [14],
    { coverage: 0.94, count: 36, plus: 3 },
    "session cache +$35, database writes −$18",
    [
      s("e1", "add", "cache", 35, "session cache added", "cache.t4g.small, one node, on demand", {
        at: "cache.tf:1",
      }),
      s(
        "e2",
        "follow",
        "db",
        -18,
        "Fewer database writes",
        "Session writes go to the cache, so db primary does less storage I/O",
        { from: "session cache added" },
      ),
    ],
  ),
  scan(
    17,
    "cheaper-media",
    "Asha R",
    "agent",
    "21T11:30",
    "c1d88e0",
    "Cache images for a week at the edge",
    [15],
    { coverage: 0.94, count: 33, mod: 1 },
    "cdn −$24",
    [
      s("f1", "change", "cdn", -24, "Fewer trips to the origin", "default_ttl: 3600 to 604800", {
        at: "media.tf:58",
      }),
    ],
  ),
  scan(
    18,
    "add-cache",
    "CJ",
    "agent",
    "21T18:05",
    "5e3f921",
    "Graviton database, one NAT gateway",
    [16],
    { coverage: 0.94, count: 34, mod: 3, minus: 2 },
    "db primary bigger +$87, nat-b removed −$41, traffic moved +$15",
    [
      s(
        "g1",
        "change",
        "db",
        87,
        "db primary made bigger",
        "instance_class: db.t3.medium to db.r6g.large",
        { at: "modules/data/main.tf:42" },
      ),
      s("g2", "remove", "natb", -37, "nat-b removed", "Hourly charge and the data it processed", {
        at: "network.tf:31",
      }),
      s("g3", "remove", "ipb", -4, "nat-b ip removed", "Public IPv4 address", {
        at: "network.tf:26",
      }),
      s("g4", "follow", "nata", 6, "nat-a carries more", "Zone b now leaves through nat-a", {
        from: "nat-b removed",
      }),
      s("g5", "follow", "xz", 9, "More traffic crosses zones", "Zone b reaches nat-a in zone a", {
        from: "nat-b removed",
      }),
    ],
  ),
  scan(
    19,
    "main",
    "CJ",
    "agent",
    "24T10:30",
    "d84c06b",
    "Merge add-cache",
    [14, 18],
    { coverage: 0.97, count: 34, plus: 3, mod: 3, minus: 2 },
    "db primary +$66, session cache +$35, nat-b −$41",
    EVENTS.flatMap((e) => e.steps),
    { events: ["load4", "pull23", "sw102"] },
  ),
  scan(
    20,
    "main",
    "Asha R",
    "agent",
    "24T15:10",
    "b19e7d4",
    "Add photo resizing and reports",
    [19],
    { coverage: 0.97, count: 46, plus: 12 },
    "data between clouds +$70, photo resizer +$61, thumbnails +$38",
    [
      s("m1", "add", "resize", 61, "photo resizer added", "3 runs for each photo, 400 ms at 1 GB", {
        at: "azure/photos/main.bicep:12",
      }),
      s("m2", "add", "thumbs", 38, "thumbnails added", "3 writes for each photo, serverless", {
        at: "azure/photos/main.bicep:48",
      }),
      s("m5", "add", "report", 6, "nightly report added", "One run a night, 9 minutes", {
        at: "aws/reports/template.yaml:8",
      }),
      s(
        "m6",
        "follow",
        "xc",
        70,
        "Data now crosses clouds",
        "484 GB of photos go to Azure and 145 GB of small ones come back",
        { from: "photo resizer added" },
      ),
      s("m3", "follow", "s3", 7, "More files stored", "The resizer writes 3 sizes back to media", {
        from: "photo resizer added",
      }),
      s("m4", "follow", "queue", 4, "More messages", "Each photo puts one message on events", {
        from: "photo resizer added",
      }),
    ],
  ),
  scan(
    21,
    "main",
    "CJ",
    "agent",
    "24T18:40",
    "3c7af05",
    "Add the feed service",
    [20],
    { coverage: 0.97, count: 52, plus: 6 },
    "feed service +$49, database writes +$5",
    [
      s(
        "o1",
        "add",
        "feed",
        49,
        "feed service added",
        "2 pods, with their share of the nodes they need",
        { at: "k8s/feed/deployment.yaml:1" },
      ),
      s(
        "o3",
        "follow",
        "xc",
        1,
        "A little more crosses clouds",
        "One small message for each photo goes to Google Cloud",
        { from: "feed service added" },
      ),
      s(
        "o2",
        "follow",
        "db",
        5,
        "A few more database writes",
        "The feed saves each photo's followers in one write",
        { from: "feed service added" },
      ),
    ],
  ),
  scan(
    22,
    "cdk",
    "Dev K",
    "agent",
    "25T09:20",
    "0f61be8",
    "Move base to CDK",
    [21],
    { coverage: 0.97, count: 59, plus: 2, mod: 1 },
    "nat-b back +$26, logs +$9. Both come from CDK's defaults",
    [
      s(
        "k1",
        "add",
        "natb",
        37,
        "nat-b added",
        "CDK's Vpc makes one gateway per zone unless told not to",
        { at: "lib/network.ts:14" },
      ),
      s("k2", "add", "ipb", 4, "nat-b ip added", "Public IPv4 address", {
        at: "lib/network.ts:14",
      }),
      s("k3", "change", "logs", 9, "Logs kept for longer", "retention: 14 to 731", {
        at: "lib/app.ts:52",
      }),
      s("k4", "follow", "nata", -6, "nat-a carries less", "Zone b has its own gateway again", {
        from: "nat-b added",
      }),
      s(
        "k5",
        "follow",
        "xz",
        -9,
        "Less traffic crosses zones",
        "Zone b no longer goes through zone a",
        { from: "nat-b added" },
      ),
    ],
    { kind: "cdk" },
  ),
];

/** What an upload in mock mode brings: the API servers become one autoscaling group. */
export const UPLOAD_STEPS: MockStep[] = [
  s("z1", "add", "asg", 134, "api group added, 1 to 4 servers", "t3.large, 2 of them on average", {
    at: "compute.tf:9",
  }),
  s("z2", "remove", "api1", -61, "api-1 removed", "Replaced by the group", { at: "compute.tf:9" }),
  s("z3", "remove", "api2", -61, "api-2 removed", "Replaced by the group", { at: "compute.tf:9" }),
  s("z4", "remove", "api3", -73, "api-3 removed", "Replaced by the group", { at: "compute.tf:9" }),
  s(
    "z5",
    "follow",
    "xz",
    12,
    "More traffic crosses zones at the evening peak",
    "New servers start in either zone",
    { from: "api group added, 1 to 4 servers" },
  ),
];

export const DEPLOYMENTS: Record<string, Deployment & { regions: string[]; about: string }> = {
  base: {
    name: "base",
    root: "./infra",
    framework: "terraform",
    providers: ["aws"],
    platform: null,
    role: "live",
    copy_of: null,
    kept_from: null,
    regions: ["Mumbai"],
    about: "Network, API, database, media",
  },
  photos: {
    name: "photos",
    root: "./azure/photos",
    framework: "bicep",
    providers: ["azure"],
    platform: null,
    role: "live",
    copy_of: null,
    kept_from: null,
    regions: ["Central India"],
    about: "Resizes photos after upload",
  },
  reports: {
    name: "reports",
    root: "./aws/reports",
    framework: "cloudformation",
    providers: ["aws"],
    platform: null,
    role: "live",
    copy_of: null,
    kept_from: null,
    regions: ["Mumbai"],
    about: "Sends a report every night",
  },
  feed: {
    name: "feed",
    root: "./k8s/feed",
    framework: "kubernetes",
    providers: ["gcp"],
    platform: "gke",
    role: "live",
    copy_of: null,
    kept_from: null,
    regions: ["Mumbai"],
    about: "Tells followers about new photos",
  },
};

/** Peak load at 1,000 users, in percent of what each part can carry. */
export const LOAD: Record<number, Record<string, number>> = {
  11: { "db|writes per second": 40, "api|CPU": 48 },
  12: {
    "db|writes per second": 192,
    "db|connections": 61,
    "api|CPU": 106,
    "nata|throughput": 11,
    "alb|capacity units": 22,
  },
  13: {
    "db|writes per second": 208,
    "db|connections": 74,
    "api|CPU": 106,
    "nata|throughput": 11,
    "alb|capacity units": 22,
  },
  14: {
    "db|writes per second": 208,
    "db|connections": 74,
    "api|CPU": 71,
    "nata|throughput": 11,
    "alb|capacity units": 22,
  },
  16: {
    "db|writes per second": 121,
    "db|connections": 74,
    "api|CPU": 71,
    "nata|throughput": 11,
    "alb|capacity units": 22,
    "cache|memory": 38,
  },
  18: {
    "db|writes per second": 53,
    "db|connections": 31,
    "api|CPU": 71,
    "nata|throughput": 23,
    "alb|capacity units": 22,
    "cache|memory": 38,
  },
};
const at = (n: number) => LOAD[n] ?? {};
LOAD[15] = at(14);
LOAD[17] = at(14);
LOAD[19] = at(18);
LOAD[20] = { ...at(18), "resize|runs at once": 48 };
LOAD[21] = { ...at(20), "feed|CPU": 62 };
LOAD[22] = { ...at(21), "nata|throughput": 11 };

export interface MockFix {
  /** Where it went in. */
  item: string;
  title: string;
  why: string;
  /** False: it moved load without fixing any. */
  helps: boolean;
  to: Record<string, number>;
  usd: number;
}

export const FIXES: Record<number, MockFix[]> = {
  12: [
    {
      item: "db",
      helps: false,
      title: "The app's writes move to this database",
      why: "",
      to: at(12),
      usd: 628,
    },
  ],
  13: [
    {
      item: "db",
      helps: false,
      title: "db primary made smaller",
      why: "db.t3.large to db.t3.medium takes fewer writes",
      to: { "db|writes per second": 208, "db|connections": 74 },
      usd: -71,
    },
  ],
  14: [
    {
      item: "api3",
      helps: true,
      title: "Third API server added",
      why: "Requests are shared by three servers",
      to: { "api|CPU": 71 },
      usd: 73,
    },
  ],
  16: [
    {
      item: "cache",
      helps: true,
      title: "Session cache added",
      why: "Session writes go to the cache, not the database",
      to: { "db|writes per second": 121, "cache|memory": 38 },
      usd: 17,
    },
  ],
  18: [
    {
      item: "db",
      helps: true,
      title: "db primary made bigger",
      why: "db.t3.medium to db.r6g.large takes more than twice the writes",
      to: { "db|writes per second": 53, "db|connections": 31 },
      usd: 87,
    },
    {
      item: "nata",
      helps: false,
      title: "nat-b removed",
      why: "Zone b now leaves through nat-a, which has room for it",
      to: { "nata|throughput": 23 },
      usd: -26,
    },
  ],
  20: [
    {
      item: "resize",
      helps: false,
      title: "Photo resizer added",
      why: "Each photo now runs it 3 times",
      to: { "resize|runs at once": 48 },
      usd: 186,
    },
  ],
  21: [
    {
      item: "feed",
      helps: false,
      title: "Feed service added",
      why: "Each photo goes to 25 followers",
      to: { "feed|CPU": 62 },
      usd: 55,
    },
  ],
  22: [
    {
      item: "natb",
      helps: false,
      title: "nat-b added back",
      why: "CDK makes one gateway per zone by default",
      to: { "nata|throughput": 11 },
      usd: 26,
    },
  ],
};

export const SCENARIOS: [string, number][] = [
  ["Evening peak", 1000],
  ["Ordinary hour", 400],
  ["Launch day", 3000],
];

/** Load of each hour as a share of the evening peak. */
export const DAY = [
  0.25, 0.2, 0.17, 0.15, 0.15, 0.18, 0.22, 0.3, 0.36, 0.38, 0.4, 0.42, 0.45, 0.44, 0.43, 0.45, 0.5,
  0.58, 0.7, 0.84, 0.95, 1, 0.8, 0.5,
];

/** Lines of a changed file: sign, text, ids of the steps it caused ("" for no price change). */
export interface MockFile {
  path: string;
  isNew?: boolean;
  at: number;
  lines: [string, string, string?][];
}

export const CODE: Record<number, MockFile[]> = {
  13: [
    {
      path: "modules/data/main.tf",
      at: 40,
      lines: [
        [" ", 'resource "aws_db_instance" "main" {'],
        [" ", '  engine         = "postgres"'],
        ["-", '  instance_class = "db.t3.large"'],
        ["+", '  instance_class = "db.t3.medium"', "b1"],
        [" ", "  multi_az       = true"],
      ],
    },
    {
      path: "search.tf",
      at: 18,
      lines: [
        ["-", 'resource "aws_opensearch_domain" "replica" {', "b2"],
        ["-", '  domain_name = "search-replica"'],
        ["-", "}"],
      ],
    },
  ],
  14: [
    {
      path: "compute.tf",
      at: 8,
      lines: [
        [" ", 'resource "aws_instance" "api" {'],
        ["-", "  count         = 2"],
        ["+", "  count         = 3", "c1"],
        [" ", '  instance_type = "t3.large"'],
      ],
    },
    {
      path: "logs.tf",
      at: 3,
      lines: [
        [" ", '  name              = "/app/api"'],
        ["-", "  retention_in_days = 90"],
        ["+", "  retention_in_days = 14", "c2"],
      ],
    },
  ],
  15: [
    {
      path: "media.tf",
      at: 20,
      lines: [
        [" ", 'resource "aws_s3_bucket_lifecycle_configuration" "media" {'],
        ["+", "  rule {"],
        ["+", '    id = "old-images"'],
        ["+", '    transition { days = 30, storage_class = "STANDARD_IA" }', "d1"],
        ["+", "  }"],
      ],
    },
  ],
  16: [
    {
      path: "cache.tf",
      isNew: true,
      at: 1,
      lines: [
        ["+", 'resource "aws_elasticache_cluster" "sessions" {'],
        ["+", '  engine          = "redis"'],
        ["+", '  node_type       = "cache.t4g.small"', "e1"],
        ["+", "  num_cache_nodes = 1"],
        ["+", "  subnet_group_name = aws_elasticache_subnet_group.private.name"],
        ["+", "}"],
      ],
    },
  ],
  17: [
    {
      path: "media.tf",
      at: 56,
      lines: [
        [" ", "  default_cache_behavior {"],
        [" ", '    viewer_protocol_policy = "redirect-to-https"'],
        ["-", "    default_ttl = 3600"],
        ["+", "    default_ttl = 604800", "f1"],
      ],
    },
  ],
  18: [
    {
      path: "modules/data/main.tf",
      at: 40,
      lines: [
        [" ", 'resource "aws_db_instance" "main" {'],
        [" ", '  engine         = "postgres"'],
        ["-", '  instance_class = "db.t3.medium"'],
        ["+", '  instance_class = "db.r6g.large"', "g1"],
        [" ", "  multi_az       = true"],
        ["-", "  max_allocated_storage = 100"],
        ["+", "  max_allocated_storage = 200", ""],
      ],
    },
    {
      path: "network.tf",
      at: 26,
      lines: [
        ["-", 'resource "aws_eip" "nat_b" {', "g3"],
        ["-", '  domain = "vpc"'],
        ["-", "}"],
        [" ", ""],
        ["-", 'resource "aws_nat_gateway" "b" {', "g2"],
        ["-", "  allocation_id = aws_eip.nat_b.id"],
        ["-", "  subnet_id     = aws_subnet.public_b.id"],
        ["-", "}"],
        [" ", ""],
        [" ", 'resource "aws_route" "private_b" {'],
        ["-", "  nat_gateway_id = aws_nat_gateway.b.id"],
        ["+", "  nat_gateway_id = aws_nat_gateway.a.id", "g4+g5"],
        [" ", "}"],
      ],
    },
  ],
  20: [
    {
      path: "azure/photos/main.bicep",
      isNew: true,
      at: 12,
      lines: [
        ["+", "resource resizer 'Microsoft.Web/sites@2024-04-01' = {"],
        ["+", "  kind: 'functionapp,linux'"],
        [
          "+",
          "  properties: { functionAppConfig: { scaleAndConcurrency: { instanceMemoryMB: 2048 } } }",
          "m1+m6+m3+m4",
        ],
        ["+", "}"],
        ["+", "resource thumbs 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {"],
        ["+", "  properties: { capabilities: [{ name: 'EnableServerless' }] }", "m2"],
        ["+", "}"],
      ],
    },
    {
      path: "aws/reports/template.yaml",
      isNew: true,
      at: 8,
      lines: [
        ["+", "Report:"],
        ["+", "  Type: AWS::Lambda::Function"],
        ["+", "  Properties: { MemorySize: 2048, Timeout: 900 }", "m5"],
      ],
    },
  ],
  21: [
    {
      path: "k8s/feed/deployment.yaml",
      isNew: true,
      at: 1,
      lines: [
        ["+", "kind: Deployment"],
        ["+", "metadata: { name: feed }"],
        ["+", "spec:"],
        ["+", "  replicas: 2", "o1+o2+o3"],
        ["+", "  template: # each pod asks for 500m CPU and 512Mi"],
      ],
    },
  ],
  22: [
    {
      path: "lib/network.ts",
      isNew: true,
      at: 12,
      lines: [
        ["+", 'this.vpc = new ec2.Vpc(this, "Main", {'],
        ["+", "  maxAzs: 2,"],
        ["+", "  // natGateways is not set, so one per zone", "k1+k2+k4+k5"],
        ["+", "});"],
      ],
    },
    {
      path: "lib/app.ts",
      isNew: true,
      at: 50,
      lines: [
        ["+", 'new logs.LogGroup(this, "App", {'],
        ["+", '  logGroupName: "/app/api",'],
        ["+", "  retention: logs.RetentionDays.TWO_YEARS,", "k3"],
        ["+", "});"],
      ],
    },
    {
      path: "k8s/feed/hpa.yaml",
      at: 9,
      lines: [
        ["-", "  maxReplicas: 8", ""],
        ["+", "  maxReplicas: 12", ""],
      ],
    },
  ],
};

/** Request flow between parts, for the diagram and the load map. */
export const EDGES: [string, string][] = [
  ["cdn", "waf"],
  ["waf", "alb"],
  ["alb", "api1"],
  ["alb", "api2"],
  ["alb", "api3"],
  ["alb", "asg"],
  ["asg", "cache"],
  ["asg", "db"],
  ["asg", "nata"],
  ["api1", "cache"],
  ["api2", "cache"],
  ["api3", "cache"],
  ["api1", "db"],
  ["api2", "db"],
  ["api3", "db"],
  ["api1", "nata"],
  ["api2", "nata"],
  ["api3", "natb"],
  ["api1", "queue"],
  ["cdn", "s3"],
  ["queue", "resize"],
  ["resize", "thumbs"],
  ["queue", "feed"],
  ["feed", "db"],
  ["report", "db"],
];
