/**
 * Mock-mode reading of benchmark tool output, so the import form can show parsed entries
 * without a server. It follows the core importers (stackweight.benchmarks.importers) for the
 * figures a person checks: the rate per dimension and the run conditions. The server's
 * importers stay the source of truth once the import endpoint is wired.
 */
import type { BenchmarkEntry, BenchmarkImportInput, BenchmarkTool } from "../benchmarks/types";

export class ImportReadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ImportReadError";
  }
}

const MAX_CHARS = 1_000_000;
const NUMBER = String.raw`([0-9]+(?:\.[0-9]+)?)`;

function field(text: string, name: string): string | null {
  const m = new RegExp(`^${name}\\s*[:=]\\s*(.+?)\\s*$`, "m").exec(text);
  return m?.[1] ?? null;
}

function num(text: string, label: string, suffix = ""): number | null {
  const m = new RegExp(`^\\s*${label}:\\s*${NUMBER}${suffix}`, "m").exec(text);
  return m?.[1] ? Number(m[1]) : null;
}

type Figure = { dimension: string; value: number };

function pgbench(text: string): { figures: Figure[]; conditions: string } {
  const kind = /^transaction type:\s*(.+?)\s*$/m.exec(text)?.[1];
  if (!kind) throw new ImportReadError("No 'transaction type' line in the pgbench output.");
  let dims: string[];
  if (kind.includes("select only")) dims = ["db_read_per_s"];
  else if (kind.includes("TPC-B") || kind.includes("simple update"))
    dims = ["db_write_per_s", "db_read_per_s"];
  else
    throw new ImportReadError(
      `Transaction type ${kind} is a custom script; its read and write mix is not known.`,
    );
  const lines = [...text.matchAll(/^tps = ([0-9]+(?:\.[0-9]+)?)\s*(?:\((.*)\))?/gm)];
  if (!lines.length) throw new ImportReadError("No 'tps = ...' line in the pgbench output.");
  const excluding = lines.find(
    (l) =>
      l[2]?.includes("without initial connection time") ||
      l[2]?.includes("excluding connections establishing"),
  );
  const tps = Number((excluding ?? lines.at(-1))?.[1]);
  const parts = [`transaction type ${kind.replace(/^<builtin: /, "").replace(/>$/, "")}`];
  for (const [name, label] of [
    ["scaling factor", "scale"],
    ["query mode", "query mode"],
    ["number of clients", "clients"],
    ["number of threads", "threads"],
    ["duration", "duration"],
    ["latency average", "latency average"],
    ["number of failed transactions", "failed transactions"],
  ] as const) {
    const v = field(text, name);
    if (v !== null) parts.push(`${label} ${v}`);
  }
  return { figures: dims.map((d) => ({ dimension: d, value: tps })), conditions: parts.join("; ") };
}

function sysbench(text: string): { figures: Figure[]; conditions: string } {
  if (!text.includes("SQL statistics:"))
    throw new ImportReadError(
      "No 'SQL statistics' in the sysbench output; only OLTP runs can be imported.",
    );
  const seconds = num(text, "total time", "s");
  if (!seconds) throw new ImportReadError("No total time in the sysbench output.");
  const reads = num(text, "read") ?? 0;
  const writes = num(text, "write") ?? 0;
  if (reads <= 0 && writes <= 0)
    throw new ImportReadError("The sysbench run made no reads or writes.");
  const parts: string[] = [];
  const threads = num(text, "Number of threads");
  if (threads !== null) parts.push(`threads ${String(threads)}`);
  parts.push(`total time ${String(seconds)} s`);
  const p95 = num(text, "95th percentile");
  if (p95 !== null) parts.push(`latency p95 ${String(p95)} ms`);
  const figures: Figure[] = [];
  if (reads > 0) figures.push({ dimension: "db_read_per_s", value: reads / seconds });
  if (writes > 0) figures.push({ dimension: "db_write_per_s", value: writes / seconds });
  return { figures, conditions: parts.join("; ") };
}

function k6(text: string): { figures: Figure[]; conditions: string } {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    throw new ImportReadError("The k6 summary is not valid JSON.");
  }
  const metrics = (data as { metrics?: Record<string, Record<string, unknown>> } | null)?.metrics;
  if (!metrics || typeof metrics !== "object")
    throw new ImportReadError("The k6 summary has no metrics.");
  const values = (m: Record<string, unknown> | undefined) =>
    (m?.values && typeof m.values === "object" ? m.values : m) as
      Record<string, unknown> | undefined;
  const rate = values(metrics.http_reqs)?.rate;
  if (typeof rate !== "number") throw new ImportReadError("The k6 summary has no http_reqs rate.");
  const parts: string[] = [];
  const failed = values(metrics.http_req_failed);
  const errorRate = typeof failed?.rate === "number" ? failed.rate : failed?.value;
  if (typeof errorRate === "number") parts.push(`error rate ${(errorRate * 100).toFixed(2)}%`);
  const p95 = values(metrics.http_req_duration)?.["p(95)"];
  if (typeof p95 === "number") parts.push(`p95 duration ${p95.toFixed(1)} ms`);
  const vus = values(metrics.vus_max)?.max;
  if (typeof vus === "number") parts.push(`max virtual users ${String(vus)}`);
  return {
    figures: [{ dimension: "api_request_per_s", value: rate }],
    conditions: parts.join("; "),
  };
}

function jmeter(text: string): { figures: Figure[]; conditions: string } {
  const rows = text
    .trim()
    .split(/\r?\n/)
    .map((l) => l.split(","));
  const header = rows[0]?.map((h) => h.trim()) ?? [];
  const body = rows.slice(1).filter((r) => r.length === header.length);
  if (!body.length) throw new ImportReadError("The JMeter CSV has no rows.");
  const throughput = header.indexOf("Throughput");
  if (throughput >= 0) {
    const label = header.indexOf("Label");
    const total = body.find((r) => r[label]?.trim() === "TOTAL") ?? body.at(-1);
    const m = /^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:\/\s*(sec|min|hour))?\s*$/.exec(
      total?.[throughput] ?? "",
    );
    if (!m?.[1]) throw new ImportReadError("The JMeter Summary Report has no readable throughput.");
    const per = m[2] === "min" ? 60 : m[2] === "hour" ? 3600 : 1;
    return {
      figures: [{ dimension: "api_request_per_s", value: Number(m[1]) / per }],
      conditions: `summary report; ${String(body.length)} rows`,
    };
  }
  const ts = header.indexOf("timeStamp");
  const elapsed = header.indexOf("elapsed");
  if (ts < 0 || elapsed < 0)
    throw new ImportReadError("The CSV is neither a JMeter results file nor a Summary Report.");
  const starts = body.map((r) => Number(r[ts]));
  const ends = body.map((r) => Number(r[ts]) + Number(r[elapsed]));
  const seconds = (Math.max(...ends) - Math.min(...starts)) / 1000;
  if (!(seconds > 0)) throw new ImportReadError("The JMeter results cover no time.");
  return {
    figures: [{ dimension: "api_request_per_s", value: body.length / seconds }],
    conditions: `results file; ${String(body.length)} samples over ${seconds.toFixed(1)} s`,
  };
}

const READERS: Record<BenchmarkTool, (text: string) => { figures: Figure[]; conditions: string }> =
  {
    pgbench,
    sysbench,
    k6,
    jmeter,
  };

/** A short stable hash, so the same run imported twice gives the same id. */
function digest(text: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).padStart(8, "0");
}

/** Reads one run into user_measured entries, or throws ImportReadError with the reason. */
export function readBenchmarkOutput(input: BenchmarkImportInput): BenchmarkEntry[] {
  if (!input.match.provider || !input.match.type)
    throw new ImportReadError("Give the provider and resource type that were tested.");
  if (input.output.length > MAX_CHARS)
    throw new ImportReadError(
      `The output is longer than ${MAX_CHARS.toLocaleString("en")} characters.`,
    );
  if (!input.output.trim()) throw new ImportReadError("Paste the tool's output or choose a file.");
  const { figures, conditions } = READERS[input.tool](input.output);
  return figures.map(({ dimension, value }) => {
    if (!(value > 0) || !Number.isFinite(value))
      throw new ImportReadError(
        `${input.tool} reported ${String(value)} for ${dimension}; a capacity must be above zero.`,
      );
    const key = JSON.stringify({ match: input.match, dimension });
    return {
      id: `user.${input.tool}.${dimension}.${input.retrieved}.${digest(key)}`,
      match: { ...input.match },
      dimension,
      capacity: value,
      formula: null,
      unit: "ops/s",
      scope: "per_resource",
      method: "user_measured",
      source: {
        title: `${input.tool} run on ${input.retrieved}`,
        url: null,
        retrieved: input.retrieved,
      },
      conditions: conditions || null,
      notes: null,
      scope_kind: "project",
    };
  });
}
