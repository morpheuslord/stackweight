import { count, dataSize } from "./format";

/** The engine's limits in the short words of tables, charts and meters. */
const DIMENSION_WORDS: Record<string, string> = {
  api_request_per_s: "requests/s",
  db_read_per_s: "DB reads/s",
  db_write_per_s: "DB writes/s",
  cache_read_per_s: "cache reads/s",
  cache_write_per_s: "cache writes/s",
  object_put_per_s: "object writes/s",
  object_get_per_s: "object reads/s",
  queue_message_per_s: "queue messages/s",
  function_invocation_per_s: "function calls/s",
  function_ms_per_s: "function time",
  push_notification_per_s: "push notifications/s",
  log_bytes_per_s: "log bytes/s",
  network_bps: "network",
  cpu_ms_per_s: "CPU",
  memory_mb: "memory",
  connections: "connections",
  storage_bytes: "storage growth",
  service_call_per_s: "service calls/s",
  scan_bytes_per_s: "bytes queried/s",
  pods: "pods",
  nodes: "nodes",
};

/**
 * Plain words for a capacity dimension: "object_put_per_s" reads "object writes/s". Sentences
 * use the longer words of lib/summary/names.
 */
export function dimensionName(dimension: string): string {
  return (
    DIMENSION_WORDS[dimension] ??
    dimension
      .replace(/^custom:/, "")
      .replace(/_per_s$/, "/s")
      .replaceAll("_", " ")
      .trim()
  );
}

/** An amount of a limit with its unit, where the limit's own name doesn't say it: "689 KB/s". */
export function amount(n: number, unit: string): string {
  if (unit.startsWith("B/")) return `${dataSize(n)}/${unit.slice(2)}`;
  return unit === "ms/s" || unit === "MB" ? `${count(n)} ${unit}` : count(n);
}

/** What a link carries, by the engine's name for it. */
const OPERATION_WORDS: Record<string, string> = {
  api_request: "requests",
  db_read: "DB reads",
  db_write: "DB writes",
  db_connection: "DB connections",
  cache_read: "cache reads",
  cache_write: "cache writes",
  object_put: "object writes",
  object_get: "object reads",
  bytes_in: "in",
  bytes_out: "out",
  bytes_stored: "stored",
  queue_message: "messages",
  function_invocation: "function calls",
  function_ms: "function time",
  cpu_ms: "CPU time",
  memory_mb: "memory",
  push_notification: "push messages",
  log_bytes: "of logs",
  service_call: "service calls",
  scan_bytes: "queried",
  disk_io: "disk operations",
  disk_bytes: "disk traffic",
};

/** Plain words for an operation: "queue_message" reads "messages". */
export function operationName(operation: string): string {
  return (
    OPERATION_WORDS[operation] ??
    operation
      .replace(/^custom:/, "")
      .replaceAll("_", " ")
      .trim()
  );
}

/** What moves along a link each second: "62.5 DB reads/s", "1.9 MB/s out", "388 ms/s CPU time". */
export function flowText(perSecond: number, operation: string): string {
  const name = operationName(operation);
  if (/bytes/.test(operation)) return `${dataSize(perSecond)}/s ${name}`;
  if (/_ms$/.test(operation)) return `${count(perSecond)} ms/s ${name}`;
  if (operation === "memory_mb") return `${count(perSecond)} MB/s ${name}`;
  return `${count(perSecond)} ${name}/s`;
}
