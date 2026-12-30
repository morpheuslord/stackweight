import type { GraphResource, GraphView, JSONValue } from "../api/types";
import { count } from "../format";
import type { Ref, Sentence } from "./text";

/** What a resource is, in words people use: singular and plural. */
const KINDS: [RegExp, string, string][] = [
  [
    /^aws_db_instance|^aws_rds|^google_sql|^azurerm_.*(sql|postgres|mysql)/,
    "database",
    "databases",
  ],
  [
    /^aws_instance$|^google_compute_instance|^azurerm_(linux_|windows_)?virtual_machine$/,
    "server",
    "servers",
  ],
  [/^aws_launch_template|^aws_autoscaling/, "server group", "server groups"],
  [
    /^aws_lb$|^aws_alb$|^aws_elb|^google_compute_(url_map|backend_service|forwarding_rule)|^azurerm_lb$|^azurerm_application_gateway/,
    "load balancer",
    "load balancers",
  ],
  [/^aws_lb_target_group/, "target group", "target groups"],
  [/^aws_lb_listener/, "listener", "listeners"],
  [
    /^aws_nat_gateway|^google_compute_router_nat|^azurerm_nat_gateway/,
    "NAT gateway",
    "NAT gateways",
  ],
  [
    /^aws_eip|^google_compute_address|^azurerm_public_ip/,
    "public IP address",
    "public IP addresses",
  ],
  [/^aws_internet_gateway/, "internet gateway", "internet gateways"],
  [/^aws_s3_bucket$|^google_storage_bucket$/, "storage bucket", "storage buckets"],
  [/^aws_s3_bucket_/, "bucket setting", "bucket settings"],
  [/^azurerm_storage/, "storage account", "storage accounts"],
  [/^aws_cloudfront|^google_compute_backend_bucket|^azurerm_cdn/, "CDN", "CDNs"],
  [/^aws_wafv2|^aws_waf/, "web firewall", "web firewalls"],
  [/^aws_cloudwatch_metric_alarm/, "alarm", "alarms"],
  [/^aws_cloudwatch_log/, "log group", "log groups"],
  [/^aws_elasticache|^google_redis|^azurerm_redis/, "cache", "caches"],
  [/^aws_lambda|^google_cloudfunctions|^azurerm_.*function_app/, "function", "functions"],
  [/^aws_sqs|^google_pubsub_subscription/, "queue", "queues"],
  [/^aws_sns|^google_pubsub_topic/, "notification topic", "notification topics"],
  [/^aws_dynamodb/, "table", "tables"],
  [/^aws_ecs/, "container service", "container services"],
  [/^aws_eks|^google_container|^azurerm_kubernetes/, "Kubernetes cluster", "Kubernetes clusters"],
  [/^aws_route53/, "DNS record", "DNS records"],
  [/^aws_athena/, "query service", "query services"],
  [/^aws_glue/, "data catalogue", "data catalogues"],
  [/^cloudflare_r2_bucket/, "storage bucket", "storage buckets"],
  [/^cloudflare_workers_kv/, "key-value store", "key-value stores"],
  [/^cloudflare_worker|^supabase_edge_function/, "function", "functions"],
  [/^cloudflare_queue/, "queue", "queues"],
  [/^cloudflare_load_balancer$/, "load balancer", "load balancers"],
  [/^cloudflare_zone$/, "CDN", "CDNs"],
  [/^cloudflare_(dns_)?record/, "DNS record", "DNS records"],
  [/^vercel_blob/, "file store", "file stores"],
  [
    /^vercel_project|^cloudflare_pages_project|^netlify_site/,
    "hosted front end",
    "hosted front ends",
  ],
  [/^(upstash|rediscloud)_/, "cache", "caches"],
  [/^twingate_account$/, "Twingate account", "Twingate accounts"],
  [/^twingate_connector$/, "Twingate connector", "Twingate connectors"],
  [/^twingate_/, "Twingate setting", "Twingate settings"],
  [/^tailscale_tailnet$/, "tailnet", "tailnets"],
  [/^tailscale_/, "Tailscale setting", "Tailscale settings"],
  [/^cloudflare_zero_trust_tunnel|^cloudflare_tunnel/, "tunnel", "tunnels"],
  [/^snowflake_warehouse|^databricks_/, "data warehouse", "data warehouses"],
  [
    /^cloudflare_d1|^supabase_(project|branch)|^neon_|^mongodbatlas_/,
    "hosted database",
    "hosted databases",
  ],
  [
    /^kubernetes_(deployment|stateful_set|daemon_?set|replica_set|replication_controller|rollout)/,
    "workload",
    "workloads",
  ],
  [/^kubernetes_(cron_)?job/, "job", "jobs"],
  [/^kubernetes_pod(_v|$)/, "pod", "pods"],
  [/^kubernetes_service(_v|$)/, "service", "services"],
  [/^kubernetes_ingress(_v|$)|^kubernetes_gateway$/, "front door", "front doors"],
  [
    /^kubernetes_horizontal_pod_autoscaler|^kubernetes_scaled_object/,
    "pod autoscaler",
    "pod autoscalers",
  ],
  [/^kubernetes_persistent_volume/, "volume", "volumes"],
  [/^kubernetes_cluster$/, "Kubernetes cluster", "Kubernetes clusters"],
  [/^outside_service$/, "outside service", "outside services"],
  [/^aws_vpc_endpoint/, "VPC endpoint", "VPC endpoints"],
  [/^aws_vpc$|^google_compute_network$|^azurerm_virtual_network$/, "network", "networks"],
  [/^aws_subnet|^google_compute_subnetwork|^azurerm_subnet$/, "subnet", "subnets"],
  [/^aws_route_table/, "route table", "route tables"],
  [
    /^aws_security_group|^azurerm_network_security_group|^google_compute_firewall/,
    "security group",
    "security groups",
  ],
  [/^aws_ebs|^aws_volume|^google_compute_disk|^azurerm_managed_disk/, "disk", "disks"],
  [/^aws_msk|^aws_kafka/, "Kafka cluster", "Kafka clusters"],
  [/^aws_iam|^google_.*iam|^azurerm_role/, "access setting", "access settings"],
  [/^aws_acm/, "certificate", "certificates"],
];

/** "database", "load balancer": what the resource is. */
export function kindOf(type: string, many = false): string {
  for (const [re, one, plural] of KINDS) if (re.test(type)) return many ? plural : one;
  const words = type.split("_").slice(1).join(" ") || type;
  return many ? `${words} resources` : `${words} resource`;
}

/** A link to the resource, by the name shown on the diagram. */
export function refTo(view: GraphView, address: string): Ref {
  const r = view.resources.find((x) => x.address === address);
  if (r) return { ref: address, text: r.label };
  const ext = view.externals.find((x) => x.id === address);
  return { ref: address, text: ext?.label ?? address };
}

/** "db primary (database)". */
export function named(view: GraphView, address: string): Sentence {
  const r = view.resources.find((x) => x.address === address);
  const ref = refTo(view, address);
  return r ? [ref, ` (${kindOf(r.type)})`] : [ref];
}

/** "a load balancer", "an alarm". */
function aKind(type: string): string {
  const kind = kindOf(type);
  return `${/^[aeiou]/i.test(kind) ? "an" : "a"} ${kind}`;
}

/** "The database db primary": a resource at the start of a sentence, its own name kept as it is. */
export function subject(view: GraphView, address: string): Sentence {
  const r = view.resources.find((x) => x.address === address);
  const ref = refTo(view, address);
  return r ? [`The ${kindOf(r.type)} `, ref] : [ref];
}

/** "messages per user". */
export function humanise(name: string): string {
  return name.replaceAll("_", " ").replace(/\s+/g, " ").trim();
}

/** The engine's limits in words people use. */
const LIMITS: Record<string, string> = {
  api_request_per_s: "requests per second",
  db_read_per_s: "reads per second",
  db_write_per_s: "writes per second",
  cache_read_per_s: "reads per second",
  cache_write_per_s: "writes per second",
  object_put_per_s: "writes per second",
  object_get_per_s: "reads per second",
  queue_message_per_s: "messages per second",
  function_invocation_per_s: "calls per second",
  function_ms_per_s: "running time",
  push_notification_per_s: "push messages per second",
  log_bytes_per_s: "log data",
  service_call_per_s: "calls per second",
  scan_bytes_per_s: "data read by queries",
  disk_io_per_s: "disk operations per second",
  disk_bytes_per_s: "disk traffic",
  network_bps: "network traffic",
  cpu_ms_per_s: "CPU time",
  memory_mb: "memory",
  storage_bytes: "stored data",
};

/** "writes/s" reads "writes per second", and "network_bps" reads "network traffic". */
export function dimensionName(dimension: string): string {
  const known = LIMITS[dimension];
  if (known) return known;
  return humanise(dimension.replace(/^custom:/, ""))
    .replace(/\/s$/, " per second")
    .replace(/ per s$/, " per second");
}

/** "requests a second", as a sentence about traffic says it. */
const aSecond = (dimension: string) =>
  dimensionName(dimension).replace(/ per second$/, " a second");

/**
 * Why nothing says how much of a limit is used, as a sentence without its full stop. The server
 * names its own types and dimensions in the reason; none of those words are for the reader.
 */
export function limitReason(type: string, reason: string): string {
  const said = reason
    .replace(/^not assessable: /, "")
    .trim()
    .replace(/\.$/, "");
  const none = /^no benchmark for \S+ on (\S+)$/.exec(said)?.[1];
  if (none) return `There is no published limit for ${aSecond(none)} of ${aKind(type)}`;
  const own = /^no benchmarks for the custom dimension (\S+)$/.exec(said)?.[1];
  if (own) return `There is no known limit for ${aSecond(own)}`;
  if (said.includes("no instance specification"))
    return "The size of its machine is not known, so its limit is not either";
  // What is left with an address, a setting or an entry of the engine in it is a missing value.
  if (/^benchmark |[a-z0-9]_[a-z0-9]/.test(said))
    return "The code does not give the values its limit depends on";
  return said.charAt(0).toUpperCase() + said.slice(1);
}

/** Names that keep their capital letter mid-sentence. */
const PROPER = new Set(["Stackweight", "Azure", "Google", "Amazon", "CloudWatch", "Kubernetes"]);

/** A server sentence used after a colon: no full stop, lower case unless it starts an acronym. */
export function clause(message: string): string {
  const s = message.trim().replace(/\.$/, "");
  const first = s.split(/[\s,:;]/)[0] ?? "";
  if (PROPER.has(first)) return s;
  // An acronym ("EBS", "NAT") keeps its capitals; "A" and ordinary words do not.
  if (first.length > 1 && first === first.toUpperCase()) return s;
  return s.charAt(0).toLowerCase() + s.slice(1);
}

/** "Instance class" for "instance_class". */
export function attributeName(name: string): string {
  const words = humanise(name)
    .split(" ")
    .map((w) => (ACRONYMS.has(w) ? w.toUpperCase() : w))
    .join(" ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Short words that read as acronyms in a setting's name ("Multi AZ", "KMS key ID"). */
const ACRONYMS = new Set([
  "az",
  "id",
  "ip",
  "ipv4",
  "ipv6",
  "gb",
  "tb",
  "mb",
  "iops",
  "cpu",
  "vpc",
  "dns",
  "ssl",
  "tls",
  "url",
  "kms",
  "arn",
  "ttl",
  "ami",
  "ebs",
  "sku",
  "http",
  "https",
  "tcp",
  "udp",
  "nat",
  "acl",
]);

/** An attribute value as words: yes and no, lists by count, maps by their entries. */
export function valueText(v: JSONValue): string {
  if (v === null) return "not set";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "number") return count(v);
  if (typeof v === "string") return v === "" ? "empty" : v;
  if (Array.isArray(v)) {
    if (!v.length) return "none";
    if (v.every((x) => typeof x === "string" || typeof x === "number"))
      return v.map(String).join(", ");
    return v.length === 1 ? "1 entry" : `${String(v.length)} entries`;
  }
  const keys = Object.keys(v);
  if (!keys.length) return "none";
  if (keys.length <= 3 && keys.every((k) => typeof v[k] !== "object" || v[k] === null))
    return keys.map((k) => `${humanise(k)}: ${valueText(v[k] ?? null)}`).join(", ");
  return keys.length === 1 ? "1 setting" : `${String(keys.length)} settings`;
}

/** Where a resource sits: "in private a, az a", "in vpc main, …", or "not tied to one region". */
export function placeOf(view: GraphView, r: GraphResource): string {
  const label = (v: JSONValue) => (typeof v === "string" && v ? (view.labels[v] ?? v) : null);
  const subnet = label(r.placement.subnet_id.value);
  const zone = label(r.placement.zone.value);
  const network = label(r.placement.network_id.value);
  const region = label(r.placement.region.value);
  if (subnet) return `in ${[subnet, zone].filter(Boolean).join(", ")}`;
  if (network) return `in ${[network, region].filter(Boolean).join(", ")}`;
  return region ? `in ${region}` : "not tied to one region";
}
