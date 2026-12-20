import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { parseSse, scanEvents, type ScanEvent } from "@/lib/api/sse";

/** A byte stream that delivers the given chunks one read at a time. */
function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  let i = 0;
  return new ReadableStream({
    pull(controller) {
      const chunk = chunks[i++];
      if (chunk === undefined) controller.close();
      else controller.enqueue(encoder.encode(chunk));
    },
  });
}

async function collect<T>(it: AsyncIterable<T>): Promise<T[]> {
  const out: T[] = [];
  for await (const x of it) out.push(x);
  return out;
}

const event = (stage: string, message = stage) =>
  `event: ${stage}\ndata: ${JSON.stringify({ stage, message, progress: null, at: "2026-12-20T10:00:00Z" })}\n\n`;

describe("parseSse", () => {
  it("joins messages split across chunks and skips comments", async () => {
    const messages = await collect(
      parseSse(
        streamOf([": keep-alive\n\nevent: par", 'sing\ndata: {"a"', ":1}\n\nda", "ta: two\n\n"]),
      ),
    );
    expect(messages).toEqual([
      { event: "parsing", data: '{"a":1}', id: null },
      { event: "message", data: "two", id: null },
    ]);
  });

  it("joins multi-line data and reads CRLF line ends", async () => {
    const messages = await collect(parseSse(streamOf(["id: 7\r\ndata: a\r\ndata: b\r\n\r\n"])));
    expect(messages).toEqual([{ event: "message", data: "a\nb", id: "7" }]);
  });

  it("dispatches a last message that has no blank line after it", async () => {
    const messages = await collect(parseSse(streamOf(["data: end"])));
    expect(messages.map((m) => m.data)).toEqual(["end"]);
  });
});

describe("scanEvents", () => {
  const respond =
    (body: string, init: ResponseInit = { status: 200 }) =>
    (request: Request) => {
      expect(request.headers.get("accept")).toBe("text/event-stream");
      return Promise.resolve(new Response(streamOf([body]), init));
    };

  it("yields scan events in order and stops after done", async () => {
    const body =
      event("queued") + event("parsing") + ": ping\n\n" + event("done") + event("parsing");
    const events: ScanEvent[] = await collect(
      scanEvents(respond(body), "http://stackweight.test/api/v1/scans/s1/events"),
    );
    expect(events.map((e) => e.stage)).toEqual(["queued", "parsing", "done"]);
    expect(events[0]).toMatchObject({ message: "queued", progress: null });
  });

  it("ignores data that is not a scan event", async () => {
    const body = 'data: not json\n\ndata: {"x":1}\n\n' + event("failed", "No files to parse");
    const events = await collect(scanEvents(respond(body), "http://stackweight.test/e"));
    expect(events).toEqual([
      expect.objectContaining({ stage: "failed", message: "No files to parse" }),
    ]);
  });

  it("throws the server's problem when the stream does not open", async () => {
    const fetcher = () =>
      Promise.resolve(
        new Response(JSON.stringify({ title: "Not Found", status: 404, detail: "No such scan." }), {
          status: 404,
          headers: { "content-type": "application/problem+json" },
        }),
      );
    const run = collect(scanEvents(fetcher, "http://stackweight.test/e"));
    await expect(run).rejects.toBeInstanceOf(ApiError);
    await expect(collect(scanEvents(fetcher, "http://stackweight.test/e"))).rejects.toThrow(
      "No such scan.",
    );
  });

  it("reports a network failure as a network error", async () => {
    const fetcher = () => Promise.reject(new TypeError("offline"));
    await expect(collect(scanEvents(fetcher, "http://stackweight.test/e"))).rejects.toMatchObject({
      status: 0,
    });
  });
});
