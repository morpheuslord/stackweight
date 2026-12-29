/**
 * MOCK FIXTURE. A small price library for mock mode: kept snapshots per provider, what the
 * active ones cover, and a few dozen price rows shaped like the rows the server stores
 * (AWS Price List, Azure Retail Prices and Google Cloud Billing Catalog), with the SKUs the
 * mock estimate's line items name.
 */
import { PRICED_PROVIDERS, providerLabel, type PricedProvider } from "../providers";
import type {
  PriceCoverage,
  PriceLibrary,
  PriceProvider,
  PriceRow,
  PriceSnapshotDetail,
} from "../api/prices-source";

export const MOCK_SNAPSHOTS = {
  aws: "0193e4a1-6a5b-7a0e-9d4d-0b1e2a3c4d01",
  awsOld: "0193dfc8-6a5b-7a0e-9d4d-0b1e2a3c4d11",
  azure: "0193e4a2-1c7d-7b4e-8f2a-5c6d7e8f9a02",
  gcp: "0193da57-3e9f-7c1a-9b4d-2e3f4a5b6c03",
  gcpFailed: "0193e4a3-7f2b-7d5c-a1e9-8b7c6d5e4f04",
} as const;

type Seed = Omit<
  PriceRow,
  | "id"
  | "snapshot_id"
  | "tier_start"
  | "tier_end"
  | "term"
  | "effective_from"
  | "description"
  | "usage_type"
  | "key_attributes"
> &
  Partial<Pick<PriceRow, "tier_start" | "tier_end" | "term" | "effective_from">>;

const KEYS: Record<string, string[]> = {
  aws: [
    "instanceType",
    "productFamily",
    "usagetype",
    "operation",
    "location",
    "operatingSystem",
    "tenancy",
    "databaseEngine",
    "deploymentOption",
    "volumeApiName",
    "leaseContractLength",
    "purchaseOption",
  ],
  azure: ["armSkuName", "productName", "skuName", "meterName", "serviceFamily", "location"],
  gcp: ["resourceFamily", "resourceGroup", "usageType", "usageUnitDescription"],
};

function row(seed: Seed, i: number): PriceRow {
  const a = seed.attributes as Record<string, string>;
  const snapshot =
    seed.provider === "aws"
      ? MOCK_SNAPSHOTS.aws
      : seed.provider === "azure"
        ? MOCK_SNAPSHOTS.azure
        : MOCK_SNAPSHOTS.gcp;
  return {
    id: `0193f0aa-0000-7000-8000-${String(i).padStart(12, "0")}`,
    snapshot_id: snapshot,
    tier_start: seed.provider === "aws" ? "0.000000" : null,
    tier_end: null,
    term: "on_demand",
    effective_from: "2026-12-01T00:00:00Z",
    ...seed,
    description: a.priceDescription ?? a.description ?? a.meterName ?? a.productName ?? null,
    usage_type: a.usagetype ?? a.usageType ?? a.meterName ?? null,
    key_attributes: Object.fromEntries(
      (KEYS[seed.provider] ?? []).filter((k) => a[k]).map((k) => [k, a[k] ?? ""]),
    ),
  };
}

const ec2 = (sku: string, type: string, usd: string, region = "ap-south-1", prefix = "APS3-") => ({
  provider: "aws",
  service: "AmazonEC2",
  sku,
  region,
  unit: "Hrs",
  usd_per_unit: usd,
  attributes: {
    instanceType: type,
    productFamily: "Compute Instance",
    usagetype: `${prefix}BoxUsage:${type}`,
    operation: "RunInstances",
    location: region === "ap-south-1" ? "Asia Pacific (Mumbai)" : region,
    operatingSystem: "Linux",
    tenancy: "Shared",
    capacitystatus: "Used",
    preInstalledSw: "NA",
    priceDescription: `$${usd} per On Demand Linux ${type} Instance Hour`,
  },
});

const rds = (sku: string, cls: string, usd: string) => ({
  provider: "aws",
  service: "AmazonRDS",
  sku,
  region: "ap-south-1",
  unit: "Hrs",
  usd_per_unit: usd,
  attributes: {
    instanceType: cls,
    productFamily: "Database Instance",
    usagetype: `APS3-Multi-AZUsage:${cls}`,
    databaseEngine: "PostgreSQL",
    deploymentOption: "Multi-AZ",
    location: "Asia Pacific (Mumbai)",
    priceDescription: `$${usd} per RDS ${cls} Multi-AZ instance hour (or partial hour) running PostgreSQL`,
  },
});

const aws = (
  sku: string,
  service: string,
  unit: string,
  usd: string,
  usagetype: string,
  productFamily: string,
  priceDescription: string,
  extra: Record<string, string> = {},
  region = "ap-south-1",
): Seed => ({
  provider: "aws",
  service,
  sku,
  region,
  unit,
  usd_per_unit: usd,
  attributes: { usagetype, productFamily, priceDescription, ...extra },
});

const SEEDS: Seed[] = [
  ec2("7QX2B8RZ4K9DUM3E.JRTCKXETXF", "t3.large", "0.0896"),
  ec2("K3P6WQ8VZ2N4HD7A.JRTCKXETXF", "t3.xlarge", "0.1792"),
  ec2("M6IL9C4Q2T8R5PXB.JRTCKXETXF", "m6i.large", "0.101"),
  ec2("M6IU2H7K5V3Q9ZRN.JRTCKXETXF", "m6i.large", "0.096", "us-east-1", ""),
  ec2("M6IE4N8J2W6Y3TQC.JRTCKXETXF", "m6i.large", "0.107", "eu-west-1", "EU-"),
  {
    ...ec2("M6IL9C4Q2T8R5PXB.4NA7Y494T4", "m6i.large", "0.0640"),
    term: "reserved",
    attributes: {
      ...ec2("x", "m6i.large", "0.064").attributes,
      leaseContractLength: "1yr",
      purchaseOption: "No Upfront",
      priceDescription: "Linux/UNIX (Amazon VPC), m6i.large reserved instance applied",
    },
  },
  rds("D3TM8K2P5R7Q4WXA.JRTCKXETXF", "db.t3.medium", "0.136"),
  rds("D3TL4V9N2B6H8QZC.JRTCKXETXF", "db.t3.large", "0.272"),
  rds("DR6G7J3X9M2K5PLE.JRTCKXETXF", "db.r6g.large", "0.296"),
  rds("DM6G2Q8T4Z6N3WRB.JRTCKXETXF", "db.m6g.large", "0.312"),
  aws(
    "RGP3S5T2K8M4Q9ZD.JRTCKXETXF",
    "AmazonRDS",
    "GB-Mo",
    "0.264",
    "APS3-RDS:Multi-AZ-GP3-Storage",
    "Database Storage",
    "$0.264 per GB-month of provisioned gp3 storage running Multi-AZ",
    { volumeApiName: "gp3", deploymentOption: "Multi-AZ" },
  ),
  aws(
    "RBKP7N3Q5T9V2XWE.JRTCKXETXF",
    "AmazonRDS",
    "GB-Mo",
    "0.095",
    "APS3-RDS:ChargedBackupUsage",
    "Storage Snapshot",
    "$0.095 per additional GB-month of backup storage exceeding free allocation",
  ),
  aws(
    "EBG3V8K2M5Q7T4ZA.JRTCKXETXF",
    "AmazonEC2",
    "GB-Mo",
    "0.0912",
    "APS3-EBS:VolumeUsage.gp3",
    "Storage",
    "$0.0912 per GB-month of General Purpose (gp3) provisioned storage - Asia Pacific (Mumbai)",
    { volumeApiName: "gp3" },
  ),
  aws(
    "ALBH4K8Q2V6N3TZB.JRTCKXETXF",
    "AWSELB",
    "Hrs",
    "0.0239",
    "APS3-LoadBalancerUsage",
    "Load Balancer-Application",
    "$0.0239 per Application LoadBalancer-hour (or partial hour)",
    { operation: "LoadBalancing:Application" },
  ),
  aws(
    "ALBL7T3M9Q2K5WXC.JRTCKXETXF",
    "AWSELB",
    "LCU-Hrs",
    "0.008",
    "APS3-LCUUsage",
    "Load Balancer-Application",
    "$0.008 per used Application load balancer capacity unit-hour (or partial hour)",
    { operation: "LoadBalancing:Application" },
  ),
  aws(
    "NATH2Q6K9T4V8M3D.JRTCKXETXF",
    "AmazonEC2",
    "Hrs",
    "0.056",
    "APS3-NatGateway-Hours",
    "NAT Gateway",
    "$0.056 per NAT Gateway Hour",
    { operation: "NatGateway" },
  ),
  aws(
    "NATB5V3T8Q2K7N9E.JRTCKXETXF",
    "AmazonEC2",
    "GB",
    "0.056",
    "APS3-NatGateway-Bytes",
    "NAT Gateway",
    "$0.056 per GB Data Processed by NAT Gateways",
    { operation: "NatGateway" },
  ),
  aws(
    "IPV4U8K3Q6T2N5ZA.JRTCKXETXF",
    "AmazonVPC",
    "Hrs",
    "0.005",
    "APS3-PublicIPv4:InUseAddress",
    "VPC Public IPv4 Address",
    "$0.005 per In-use public IPv4 address per hour",
  ),
  {
    ...aws(
      "S3ST4R8K2Q6V3TZB.WGV2NNQ8XG",
      "AmazonS3",
      "GB-Mo",
      "0.025",
      "APS3-TimedStorage-ByteHrs",
      "Storage",
      "$0.025 per GB - first 50 TB / month of storage used",
      { storageClass: "General Purpose", volumeType: "Standard" },
    ),
    tier_end: "51200.000000",
  },
  {
    ...aws(
      "S3ST4R8K2Q6V3TZB.WGV2NNQ8XG",
      "AmazonS3",
      "GB-Mo",
      "0.024",
      "APS3-TimedStorage-ByteHrs",
      "Storage",
      "$0.024 per GB - next 450 TB / month of storage used",
      { storageClass: "General Purpose", volumeType: "Standard" },
    ),
    tier_start: "51200.000000",
    tier_end: "512000.000000",
  },
  {
    ...aws(
      "S3ST4R8K2Q6V3TZB.WGV2NNQ8XG",
      "AmazonS3",
      "GB-Mo",
      "0.023",
      "APS3-TimedStorage-ByteHrs",
      "Storage",
      "$0.023 per GB - storage used / month over 500 TB",
      { storageClass: "General Purpose", volumeType: "Standard" },
    ),
    tier_start: "512000.000000",
  },
  aws(
    "S3RQ2T7K4V9Q3NMC.JRTCKXETXF",
    "AmazonS3",
    "Requests",
    "0.000005",
    "APS3-Requests-Tier1",
    "API Request",
    "$0.005 per 1,000 PUT, COPY, POST, or LIST requests",
  ),
  {
    ...aws(
      "CFIN6K2Q8T4V3MZD.JRTCKXETXF",
      "AmazonCloudFront",
      "GB",
      "0.109",
      "IN-DataTransfer-Out-Bytes",
      "Data Transfer",
      "$0.109 per GB - first 10 TB / month data transfer out (India)",
      { location: "India" },
      "IN",
    ),
    tier_end: "10240.000000",
  },
  aws(
    "CFRQ9V3T5K2Q8NXE.JRTCKXETXF",
    "AmazonCloudFront",
    "Requests",
    "0.0000012",
    "IN-Requests-Tier2-HTTPS",
    "Request",
    "$0.0120 per 10,000 HTTPS requests (India)",
    { location: "India" },
    "IN",
  ),
  aws(
    "CWAL3K7Q2T9V4MZA.JRTCKXETXF",
    "AmazonCloudWatch",
    "Alarms",
    "0.10",
    "APS3-CW:AlarmMonitorUsage",
    "Alarm",
    "$0.10 per alarm metric month - first 10 alarm metrics are free",
  ),
  aws(
    "CWLI5T2K8Q4V7NXB.JRTCKXETXF",
    "AmazonCloudWatch",
    "GB",
    "0.50",
    "APS3-DataProcessing-Bytes",
    "Data Payload",
    "$0.50 per GB custom log data ingested - first 5 GB per month of log data ingested is free",
  ),
  aws(
    "CWLS8Q3T6K2V9MZC.JRTCKXETXF",
    "AmazonCloudWatch",
    "GB-Mo",
    "0.03",
    "APS3-TimedStorage-ByteHrs",
    "Storage Snapshot",
    "$0.03 per GB-mo of log storage",
  ),
  aws(
    "WAFA4V8K2Q6T3NZD.JRTCKXETXF",
    "awswaf",
    "WebACL",
    "5.00",
    "APS3-WebACLV2",
    "Web Application Firewall",
    "$5.00 per web ACL per month (prorated hourly)",
  ),
  aws(
    "DTRG2K6Q9T3V8MXE.JRTCKXETXF",
    "AWSDataTransfer",
    "GB",
    "0.01",
    "APS3-DataTransfer-Regional-Bytes",
    "Data Transfer",
    "$0.010 per GB - regional data transfer - in/out/between EC2 AZs or using elastic IPs or ELB",
  ),
  {
    provider: "azure",
    service: "Virtual Machines",
    sku: "6f3c9a1e-2b4d-4e8f-9a7c-1d2e3f4a5b6c",
    region: "centralindia",
    unit: "1 Hour",
    usd_per_unit: "0.096",
    tier_start: "0.000000",
    attributes: {
      armSkuName: "Standard_D2s_v5",
      productName: "Virtual Machines DSv5 Series",
      skuName: "D2s v5",
      meterName: "D2s v5",
      serviceFamily: "Compute",
      location: "IN Central",
      type: "Consumption",
    },
  },
  {
    provider: "azure",
    service: "Bandwidth",
    sku: "9b2e7d4c-1a3f-4b6e-8c5d-7e9f0a1b2c3d",
    region: "centralindia",
    unit: "1 GB",
    usd_per_unit: "0.0875",
    tier_start: "100.000000",
    attributes: {
      productName: "Rtn Preference: MGN",
      skuName: "Standard",
      meterName: "Standard Data Transfer Out",
      serviceFamily: "Networking",
      location: "IN Central",
      type: "Consumption",
    },
  },
  {
    provider: "gcp",
    service: "Compute Engine",
    sku: "C8B4-2E4F-63A1",
    region: "asia-south1",
    unit: "h",
    usd_per_unit: "0.0379",
    attributes: {
      skuId: "C8B4-2E4F-63A1",
      description: "N2 Instance Core running in Mumbai",
      resourceFamily: "Compute",
      resourceGroup: "N2Standard",
      usageType: "OnDemand",
      usageUnitDescription: "hour",
    },
  },
  {
    provider: "gcp",
    service: "Compute Engine",
    sku: "4A7D-91C2-0E5B",
    region: "asia-south1",
    unit: "GiBy.h",
    usd_per_unit: "0.0051",
    attributes: {
      skuId: "4A7D-91C2-0E5B",
      description: "N2 Instance Ram running in Mumbai",
      resourceFamily: "Compute",
      resourceGroup: "N2Standard",
      usageType: "OnDemand",
      usageUnitDescription: "gibibyte hour",
    },
  },
];

export const MOCK_PRICE_ROWS: PriceRow[] = SEEDS.map(row);

/** The SKU the mock estimate prices each cost line with, by resource type and component. */
const LINE_SKUS: Record<string, string> = {
  "aws_instance:compute:t3.large": "7QX2B8RZ4K9DUM3E.JRTCKXETXF",
  "aws_instance:compute:t3.xlarge": "K3P6WQ8VZ2N4HD7A.JRTCKXETXF",
  "aws_instance:root_volume": "EBG3V8K2M5Q7T4ZA.JRTCKXETXF",
  "aws_instance:cross_zone": "DTRG2K6Q9T3V8MXE.JRTCKXETXF",
  "aws_db_instance:compute:db.t3.medium": "D3TM8K2P5R7Q4WXA.JRTCKXETXF",
  "aws_db_instance:compute:db.t3.large": "D3TL4V9N2B6H8QZC.JRTCKXETXF",
  "aws_db_instance:compute:db.r6g.large": "DR6G7J3X9M2K5PLE.JRTCKXETXF",
  "aws_db_instance:compute:db.m6g.large": "DM6G2Q8T4Z6N3WRB.JRTCKXETXF",
  "aws_db_instance:storage": "RGP3S5T2K8M4Q9ZD.JRTCKXETXF",
  "aws_db_instance:replication": "DTRG2K6Q9T3V8MXE.JRTCKXETXF",
  "aws_db_instance:backup": "RBKP7N3Q5T9V2XWE.JRTCKXETXF",
  "aws_lb:hours": "ALBH4K8Q2V6N3TZB.JRTCKXETXF",
  "aws_lb:lcu": "ALBL7T3M9Q2K5WXC.JRTCKXETXF",
  "aws_lb:ipv4": "IPV4U8K3Q6T2N5ZA.JRTCKXETXF",
  "aws_nat_gateway:hours": "NATH2Q6K9T4V8M3D.JRTCKXETXF",
  "aws_nat_gateway:processing": "NATB5V3T8Q2K7N9E.JRTCKXETXF",
  "aws_eip:ipv4": "IPV4U8K3Q6T2N5ZA.JRTCKXETXF",
  "aws_s3_bucket:storage": "S3ST4R8K2Q6V3TZB.WGV2NNQ8XG",
  "aws_s3_bucket:requests": "S3RQ2T7K4V9Q3NMC.JRTCKXETXF",
  "aws_cloudfront_distribution:egress": "CFIN6K2Q8T4V3MZD.JRTCKXETXF",
  "aws_cloudfront_distribution:requests": "CFRQ9V3T5K2Q8NXE.JRTCKXETXF",
  "aws_cloudwatch_metric_alarm:alarm": "CWAL3K7Q2T9V4MZA.JRTCKXETXF",
  "aws_cloudwatch_log_group:ingestion": "CWLI5T2K8Q4V7NXB.JRTCKXETXF",
  "aws_cloudwatch_log_group:storage": "CWLS8Q3T6K2V9MZC.JRTCKXETXF",
  "aws_wafv2_web_acl:acl": "WAFA4V8K2Q6T3NZD.JRTCKXETXF",
};

/** The mock SKU of a priced line, or null when the mock library has none for it. */
export function mockLineSku(type: string, component: string, cls: string | null): string | null {
  return (
    (cls ? LINE_SKUS[`${type}:${component}:${cls}`] : undefined) ??
    LINE_SKUS[`${type}:${component}`] ??
    null
  );
}

const NIGHTLY: PriceLibrary["schedule"] = {
  cron: "0 2 * * *",
  timezone: "UTC",
  next_runs: ["2026-12-20T02:00:00Z", "2026-12-21T02:00:00Z", "2026-12-22T02:00:00Z"],
};

function snap(
  provider: string,
  id: string,
  status: PriceSnapshotDetail["status"],
  started: string,
  rows: number,
  extra: Partial<PriceSnapshotDetail> = {},
): PriceSnapshotDetail {
  const finished = new Date(new Date(started).getTime() + 41 * 60_000).toISOString();
  const origin =
    provider === "aws"
      ? "AWS Price List bulk files"
      : provider === "azure"
        ? "Azure Retail Prices API"
        : provider === "gcp"
          ? "Google Cloud Billing Catalog API"
          : "Published pricing pages";
  return {
    id,
    provider,
    status,
    source: "fetch",
    started_at: started,
    activated_at: status === "active" || status === "superseded" ? finished : null,
    row_count: rows,
    origin,
    finished_at: status === "building" ? null : finished,
    failure: null,
    stalled: false,
    forced: false,
    problems: [],
    kept_rows: 0,
    service_prices: [],
    services:
      status === "failed"
        ? 0
        : provider === "aws"
          ? 21
          : provider === "azure"
            ? 14
            : provider === "gcp"
              ? 9
              : 1,
    estimated_bytes: status === "building" ? null : Math.round(rows * 1210),
    ...extra,
  };
}

/** Prices read from each platform's pages, and the ones a page no longer gave. */
const PLATFORM_ROWS: [PricedProvider, number, string[]][] = [
  ["cloudflare", 23, []],
  ["vercel", 43, []],
  ["netlify", 6, []],
  ["supabase", 19, []],
  ["neon", 5, []],
  ["mongodbatlas", 20, []],
  [
    "upstash",
    17,
    [
      "https://upstash.com/pricing/redis storage: the page no longer says 'Storage: {amount} per GB'",
    ],
  ],
  ["twingate", 2, []],
  ["tailscale", 3, []],
];

const pulling = new Set<string>();

/** Mock mode's "Pull now": the provider shows a pull in progress until the page reloads. */
export function mockStartPull(providers: string[]) {
  for (const p of providers) pulling.add(p);
}

export function mockLibrary(): PriceLibrary {
  const aws = snap("aws", MOCK_SNAPSHOTS.aws, "active", "2026-12-19T02:00:04Z", 8_712_406);
  const awsOld = snap(
    "aws",
    MOCK_SNAPSHOTS.awsOld,
    "superseded",
    "2026-12-18T02:00:03Z",
    8_698_115,
  );
  const azure = snap("azure", MOCK_SNAPSHOTS.azure, "active", "2026-12-19T02:00:05Z", 1_884_310);
  const gcp = snap("gcp", MOCK_SNAPSHOTS.gcp, "active", "2026-12-17T02:00:06Z", 96_220);
  const gcpFailed = snap("gcp", MOCK_SNAPSHOTS.gcpFailed, "failed", "2026-12-19T02:00:06Z", 0, {
    failure: "The pricing worker could not reach the provider's price list.",
  });
  const total = (8_712_406 + 8_698_115 + 1_884_310 + 96_220) * 1210;
  const running = (provider: string) =>
    pulling.has(provider)
      ? snap(
          provider,
          `0193e8b0-4c2d-7e6f-b3a1-9c8d7e6f5a0${String((PRICED_PROVIDERS as string[]).indexOf(provider))}`,
          "building",
          "2026-12-19T10:52:00Z",
          0,
        )
      : null;
  return {
    providers: [
      {
        provider: "aws",
        label: "AWS",
        source: "AWS Price List bulk files",
        configured: true,
        not_configured: null,
        regions_limit: null,
        schedule: NIGHTLY,
        active: aws,
        running: running("aws"),
        snapshots: [aws, awsOld],
        estimated_bytes: (8_712_406 + 8_698_115) * 1210,
      },
      {
        provider: "azure",
        label: "Azure",
        source: "Azure Retail Prices API",
        configured: true,
        not_configured: null,
        regions_limit: null,
        schedule: NIGHTLY,
        active: azure,
        running: running("azure"),
        snapshots: [azure],
        estimated_bytes: 1_884_310 * 1210,
      },
      {
        provider: "gcp",
        label: "Google Cloud",
        source: "Google Cloud Billing Catalog API",
        configured: true,
        not_configured: null,
        regions_limit: null,
        schedule: NIGHTLY,
        active: gcp,
        running: running("gcp"),
        snapshots: [gcpFailed, gcp],
        estimated_bytes: 96_220 * 1210,
      },
      ...PLATFORM_ROWS.map(([provider, rows, problems], i) => {
        const id = `0193e4a1-7b2c-7d40-8e55-1f2a3b4c5d${String(60 + i)}`;
        const active = snap(provider, id, "active", "2026-12-19T02:00:07Z", rows, {
          problems,
          kept_rows: problems.length,
        });
        return {
          provider,
          label: providerLabel(provider),
          source: "Published pricing pages",
          configured: true,
          not_configured: null,
          regions_limit: null,
          schedule: NIGHTLY,
          active,
          running: running(provider),
          snapshots: [active],
          estimated_bytes: rows * 1210,
        };
      }),
    ],
    schedule: NIGHTLY,
    keep_snapshots: 3,
    disk: {
      table_bytes: Math.round(total * 0.74),
      index_bytes: Math.round(total * 0.26),
      total_bytes: total,
    },
  };
}

const AWS_SERVICES: [string, number, number][] = [
  ["AmazonEC2", 6_412_880, 34],
  ["AmazonRDS", 912_406, 33],
  ["AmazonS3", 61_220, 34],
  ["AmazonCloudFront", 4_180, 13],
  ["AmazonCloudWatch", 48_960, 34],
  ["AWSELB", 3_960, 34],
  ["AmazonVPC", 9_520, 34],
  ["AWSDataTransfer", 412_870, 36],
  ["awswaf", 2_040, 34],
  ["AmazonElastiCache", 188_340, 32],
  ["AmazonDynamoDB", 6_830, 34],
  ["AWSLambda", 5_440, 34],
];

const AWS_REGIONS = [
  "af-south-1",
  "ap-east-1",
  "ap-northeast-1",
  "ap-northeast-2",
  "ap-northeast-3",
  "ap-south-1",
  "ap-south-2",
  "ap-southeast-1",
  "ap-southeast-2",
  "ca-central-1",
  "eu-central-1",
  "eu-north-1",
  "eu-west-1",
  "eu-west-2",
  "eu-west-3",
  "me-south-1",
  "sa-east-1",
  "us-east-1",
  "us-east-2",
  "us-west-1",
  "us-west-2",
];

export function mockCoverage(provider: PriceProvider): PriceCoverage | null {
  const library = mockLibrary().providers.find((p) => p.provider === provider);
  const active = library?.active;
  if (!library || !active) return null;
  const services: [string, number, number][] =
    provider === "aws"
      ? AWS_SERVICES
      : provider === "azure"
        ? [
            ["Virtual Machines", 1_402_118, 60],
            ["Storage", 268_040, 60],
            ["Bandwidth", 2_310, 62],
            ["Azure Database for PostgreSQL", 96_402, 58],
            ["Load Balancer", 1_240, 60],
          ]
        : provider !== "gcp"
          ? [[providerLabel(provider), active.row_count, 1]]
          : [
              ["Compute Engine", 71_406, 40],
              ["Cloud Storage", 9_810, 40],
              ["Cloud SQL", 12_604, 39],
              ["Networking", 2_400, 40],
            ];
  const regions =
    provider === "aws"
      ? AWS_REGIONS
      : provider === "azure"
        ? ["centralindia", "eastus", "eastus2", "southindia", "westeurope", "westus2"]
        : ["asia-south1", "europe-west1", "us-central1", "us-east1"];
  const total = active.row_count;
  const weight = (r: string) => (r.startsWith("us-east-1") || r === "eastus" ? 1.4 : 1);
  const sum = regions.reduce((s, r) => s + weight(r), 0);
  return {
    provider,
    snapshot_id: active.id,
    row_count: total,
    services: services.map(([name, rows, count]) => ({ name, rows, count })),
    regions: regions.map((name) => ({
      name,
      rows: Math.round((total * weight(name)) / sum),
      count: provider === "aws" ? 12 : services.length,
    })),
    regions_limit: null,
    missing_regions: [],
    estimated_bytes: active.estimated_bytes,
  };
}
