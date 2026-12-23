/**
 * Server-sent events over fetch. EventSource cannot report HTTP errors as problem documents
 * and reconnects on its own after the stream ends, so the scan progress stream is read with
 * fetch and parsed here (https://html.spec.whatwg.org/multipage/server-sent-events.html).
 */
import type { CalcProgress, CalcStep } from "../progress";
import { toProblem } from "./client";
import { ApiError } from "./errors";

export interface SseMessage {
  event: string;
  data: string;
  id: string | null;
}

/** Splits a text stream into SSE messages. Comments and messages without data are skipped. */
export async function* parseSse(stream: ReadableStream<Uint8Array>): AsyncGenerator<SseMessage> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let event = "";
  let data: string[] = [];
  let id: string | null = null;

  const dispatch = (): SseMessage | null => {
    const message = data.length ? { event: event || "message", data: data.join("\n"), id } : null;
    event = "";
    data = [];
    return message;
  };

  const take = function* (final: boolean): Generator<SseMessage> {
    const lines = buffer.split(/\r\n|\r|\n/);
    buffer = final ? "" : (lines.pop() ?? "");
    for (const line of lines) {
      if (line === "") {
        const message = dispatch();
        if (message) yield message;
        continue;
      }
      if (line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
      else if (field === "id") id = value;
    }
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      yield* take(false);
    }
    buffer += decoder.decode();
    yield* take(true);
    const last = dispatch();
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}

/** Scan stages in the order the server reports them. */
export const SCAN_STAGES = [
  "queued",
  "extracting",
  "parsing",
  "building_graph",
  "evaluating",
] as const;

export type ScanStage = (typeof SCAN_STAGES)[number] | "done" | "failed";

export interface ScanEvent {
  stage: ScanStage;
  message: string;
  progress: number | null;
  /** While evaluating: the engine's step, with counts and the time left when known. */
  step: Exclude<CalcStep, "queued"> | null;
  done: number | null;
  total: number | null;
  eta_seconds: number | null;
  at: string;
}

const STEPS = new Set(["scenario", "load", "saturation", "pricing", "sweep"]);

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** The calculation progress an event reports, or null for events that are not part of one. */
export function toCalcProgress(event: ScanEvent): CalcProgress | null {
  if (event.stage === "queued") {
    return {
      step: "queued",
      message: event.message,
      fraction: null,
      done: null,
      total: null,
      eta_seconds: null,
    };
  }
  if (event.stage !== "evaluating") return null;
  return {
    step: event.step ?? "scenario",
    message: event.message,
    fraction: event.progress,
    done: event.done,
    total: event.total,
    eta_seconds: event.eta_seconds,
  };
}

function isScanEvent(value: unknown): value is ScanEvent {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return typeof v.stage === "string" && typeof v.message === "string";
}

/**
 * Reads a progress stream (GET /scans/{id}/events or /evaluation-progress/{token}/events)
 * until `done` or `failed` (the server then closes the stream). Messages that are not
 * progress events are ignored.
 */
export async function* scanEvents(
  fetchImpl: (request: Request) => Promise<Response>,
  url: string,
  signal?: AbortSignal,
): AsyncGenerator<ScanEvent> {
  let response: Response;
  try {
    response = await fetchImpl(
      new Request(url, {
        headers: { Accept: "text/event-stream" },
        credentials: "same-origin",
        ...(signal ? { signal } : {}),
      }),
    );
  } catch (cause) {
    throw new ApiError({
      type: "about:blank",
      title: "Network error",
      status: 0,
      detail: `The progress stream did not open (${cause instanceof Error ? cause.message : "network error"}). Reload the page to see the scan's status.`,
    });
  }
  if (!response.ok || !response.body) {
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    throw new ApiError(toProblem(response.status, body));
  }
  for await (const message of parseSse(response.body)) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(message.data);
    } catch {
      continue;
    }
    if (!isScanEvent(parsed)) continue;
    const raw = parsed as unknown as Record<string, unknown>;
    const step = typeof raw.step === "string" && STEPS.has(raw.step) ? raw.step : null;
    const event: ScanEvent = {
      stage: parsed.stage,
      message: parsed.message,
      progress: num(raw.progress),
      step: step as ScanEvent["step"],
      done: num(raw.done),
      total: num(raw.total),
      eta_seconds: num(raw.eta_seconds),
      at: typeof parsed.at === "string" ? parsed.at : new Date().toISOString(),
    };
    yield event;
    if (event.stage === "done" || event.stage === "failed") return;
  }
}
