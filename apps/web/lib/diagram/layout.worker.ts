/// <reference lib="webworker" />
/** Runs ELK off the main thread. Receives { id, graph } and posts { id, graph } or { id, error }. */
import ELK from "elkjs/lib/elk.bundled.js";
import type { ElkNode } from "elkjs/lib/elk-api";

const elk = new ELK();

self.onmessage = (event: MessageEvent<{ id: number; graph: ElkNode }>) => {
  const { id, graph } = event.data;
  elk.layout(graph).then(
    (laid) => {
      self.postMessage({ id, graph: laid });
    },
    (error: unknown) => {
      self.postMessage({ id, error: String(error) });
    },
  );
};
