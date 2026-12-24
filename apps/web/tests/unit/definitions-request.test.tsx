import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RequestForm } from "@/components/definitions/RequestForm";
import { ServiceForm } from "@/components/definitions/ServiceForm";
import { previewTrace } from "@/lib/definitions/preview";
import {
  readServices,
  setRequestSize,
  setServicePrice,
  setStepField,
} from "@/lib/definitions/request";
import { parse, readActions } from "@/lib/definitions/yamlDoc";
import { pace } from "@/lib/format";
import { shopDefinitions, shopEvaluation } from "@/lib/mocks/shop";

const yaml = `version: 1
actions:
  order:
    rate: "drivers.orders"
    request:
      path: [cloudflare_zone.shop, {type: aws_lb}]
      at: "aws_instance.api[*]"
      body: 4KB
      reply: 1KB
      steps:
        - {do: compute, time: 20ms}
        # the queue is in the same region
        - {do: queue_message, to: aws_sqs_queue.orders, send: 2KB, share: 0.5}
services:
  payments: {kind: api, host: api.stripe.com, label: Stripe}
`;

const order = (text: string) => {
  const request = readActions(parse(text))[0]?.request;
  if (!request) throw new Error("no request");
  return request;
};

describe("requests in the form", () => {
  it("reads the way in and the steps in plain words", () => {
    const r = order(yaml);
    expect(r.way).toEqual(["cloudflare_zone.shop", "every aws_lb", "aws_instance.api[*]"]);
    expect(r.steps.map((s) => [s.kind, s.values.time, s.values.send, s.notes])).toEqual([
      ["compute", "20ms", "", []],
      ["queue_message", "", "2KB", ["in 50% of requests"]],
    ]);
  });

  it("edits one field and keeps comments and the rest of the script", () => {
    const doc = parse(yaml);
    setStepField(doc, "order", 1, "wait", "8ms");
    setStepField(doc, "order", 1, "send", "");
    setRequestSize(doc, "order", "reply", "2000");
    const out = doc.toString();
    expect(out).toContain("# the queue is in the same region");
    expect(out).toMatch(/do: queue_message, to: aws_sqs_queue\.orders, share: 0\.5, wait: 8ms/);
    expect(out).toContain("reply: 2000\n");
  });

  it("gives a service a price, and drops the price with its last figure", () => {
    const doc = parse(yaml);
    expect(readServices(doc)).toMatchObject([
      { name: "payments", label: "Stripe", what: "api at api.stripe.com", priced: false },
    ]);
    setServicePrice(doc, "payments", "per_call", "0.0009");
    expect(readServices(doc)[0]).toMatchObject({ priced: true, price: { per_call: "0.0009" } });
    setServicePrice(doc, "payments", "per_call", "");
    expect(readServices(doc)[0]?.priced).toBe(false);
    expect(doc.toString()).not.toContain("price");
  });

  it("marks an assumed value and reports each edit", () => {
    const onStep = vi.fn();
    render(<RequestForm action="order" request={order(yaml)} onSize={vi.fn()} onStep={onStep} />);
    const wait = screen.getByRole("textbox", { name: "Put on the queue, step 2: time" });
    expect(wait).toHaveAttribute("placeholder", "assumed");
    fireEvent.change(wait, { target: { value: "8ms" } });
    expect(onStep).toHaveBeenCalledWith(1, "wait", "8ms");
  });

  it("says when a service has no price", () => {
    render(<ServiceForm services={readServices(parse(yaml))} onPrice={vi.fn()} />);
    expect(screen.getByText("price unknown")).toBeInTheDocument();
  });

  it("previews each step with its rate and time", async () => {
    const [set, evaluation] = await Promise.all([shopDefinitions(), shopEvaluation("s")]);
    const page = readActions(parse(set.source_yaml)).find((a) => a.name === "open_page");
    if (!page) throw new Error("no open_page");
    const lines = previewTrace(page, [], evaluation, new Set()).map((l) => l.text);
    expect(lines).toContain("Work on the CPU 4.63/s, 25 ms");
    expect(lines).toContain("Call 4.63/s, 60 ms at cloudflare_zone.shop");
  });
});

describe("pace", () => {
  it("picks a unit that never rounds a slow rate to nothing", () => {
    expect([4.6296, 0.0231, 2 / 3600, 3 / 86400, 0].map(pace)).toEqual([
      "4.63/s",
      "1.39/min",
      "2/h",
      "3/day",
      "0/s",
    ]);
  });
});
