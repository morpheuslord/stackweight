import type { ElkNode } from "elkjs/lib/elk-api";
import { applyLayout, edgeRoutes, toElkGraph } from "./elk";
import { nestedLayout } from "./nested";
import type { EdgeRoutes, FlowEdge, FlowNode, ViewMode } from "./types";

let worker: Worker | null = null;
let seq = 0;
const waiting = new Map<number, { resolve: (g: ElkNode) => void; reject: (e: Error) => void }>();

function getWorker(): Worker | null {
  if (typeof Worker === "undefined") return null;
  if (!worker) {
    worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (event: MessageEvent<{ id: number; graph?: ElkNode; error?: string }>) => {
      const job = waiting.get(event.data.id);
      waiting.delete(event.data.id);
      if (!job) return;
      if (event.data.graph) job.resolve(event.data.graph);
      else job.reject(new Error(event.data.error ?? "Layout failed"));
    };
  }
  return worker;
}

async function runElk(graph: ElkNode): Promise<ElkNode> {
  const w = getWorker();
  if (!w) {
    // No Worker (tests, very old browsers): lay out on the main thread.
    const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
    return new ELK().layout(graph);
  }
  return new Promise((resolve, reject) => {
    seq += 1;
    waiting.set(seq, { resolve, reject });
    w.postMessage({ id: seq, graph });
  });
}

export interface Laid {
  nodes: FlowNode[];
  routes: EdgeRoutes;
}

/**
 * Positions the nodes and routes the edges. Network packs the containment frames with the
 * nested layout (see nested.ts) and flows down; Flow has no frames and runs ELK's layered
 * layout left to right in a Web Worker, keeping ELK's orthogonal routes.
 */
export async function layout(
  nodes: FlowNode[],
  edges: FlowEdge[],
  mode: Exclude<ViewMode, "flat"> = "network",
): Promise<Laid> {
  if (mode === "network") return nestedLayout(nodes, edges);
  const laid = await runElk(toElkGraph(nodes, edges, mode));
  return { nodes: applyLayout(nodes, laid), routes: edgeRoutes(laid) };
}
