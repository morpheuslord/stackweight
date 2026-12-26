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
