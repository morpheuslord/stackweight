import type { ElkNode } from "elkjs/lib/elk-api";
import { applyLayout, toElkGraph } from "./elk";
import type { FlowEdge, FlowNode } from "./types";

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

/** Positions nodes with ELK layered layout (hierarchy included), in a Web Worker. */
export async function layout(nodes: FlowNode[], edges: FlowEdge[]): Promise<FlowNode[]> {
  const laid = await runElk(toElkGraph(nodes, edges));
  return applyLayout(nodes, laid);
}
