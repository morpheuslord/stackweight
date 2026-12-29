import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  KINDS,
  addresses,
  amountProblem,
  channelProblem,
  deliveryWords,
  limitWords,
  plainAmount,
} from "@/lib/alerts";
import { createHttpAlerts, type AlertDelivery } from "@/lib/api/alerts-source";
import { createJsonClient } from "@/lib/api/json-client";
import { CI_FILES } from "@/lib/ci-files";

const rule = (kind: (typeof KINDS)[number]["id"], amount: string | null, percent = false) => ({
  kind,
  amount,
  percent,
});

describe("alerts in words", () => {
  it("says every limit in a few words", () => {
    expect(limitWords(rule("cost_rise", "50"))).toBe("By more than $50 in one step");
    expect(limitWords(rule("cost_rise", "7.5", true))).toBe("By more than 7.5% in one step");
    expect(limitWords(rule("budget", "14000"))).toBe("Over $14,000 a month");
    expect(limitWords(rule("users", null))).toBe("Fewer than the load definition asks for");
    expect(limitWords(rule("users", "1000"))).toBe("Fewer than 1,000");
    expect(limitWords(rule("old_prices", "1"))).toBe("More than 1 day old");
    for (const k of KINDS) expect(limitWords(rule(k.id, "2"))).not.toBe("");
  });

  it("takes amounts as people write them, and refuses what is none", () => {
    for (const ok of ["100", "$1,400", "7.5%", " 12 "]) {
      expect(amountProblem("cost_rise", ok)).toBeUndefined();
      expect(plainAmount(ok)).toMatch(/^[\d.]+$/);
    }
    for (const bad of ["", "0", "-5", "1e9", "ten", "1.234"])
      expect(amountProblem("budget", bad)).toBeDefined();
    expect(amountProblem("users", "")).toBeUndefined();
    expect(amountProblem("scan_failed", "")).toBeUndefined();
  });

  it("checks where a message goes", () => {
    expect(addresses("a@b.co, c@d.co;e@f.co\n")).toEqual(["a@b.co", "c@d.co", "e@f.co"]);
    expect(channelProblem("email", "a@b.co, nobody")).toContain('"nobody"');
    expect(channelProblem("email", " ")).toBeDefined();
    expect(channelProblem("slack", "http://hooks.slack.com/x")).toBeDefined();
    expect(channelProblem("webhook", "https://localhost/x")).toBeDefined();
    expect(channelProblem("webhook", "https://alerts.example.com/x")).toBeUndefined();
  });

  it("tells a message that is tried again from one that has not left yet", () => {
    const d = { status: "pending", attempts: 0, error: null } as AlertDelivery;
    expect(deliveryWords(d)).toEqual({ text: "waiting", tone: "neutral" });
    expect(deliveryWords({ ...d, attempts: 1, error: "It answered 503." }).tone).toBe("mid");
    expect(deliveryWords({ ...d, status: "failed" }).tone).toBe("high");
  });
});

describe("the server's endpoints", () => {
  it("are called as the API reference has them", async () => {
    const seen: string[] = [];
    const client = createJsonClient({
      baseUrl: "https://sw.test",
      cookies: () => "",
      fetch: async (r) => {
        const body = r.method === "GET" || r.method === "DELETE" ? "" : await r.text();
        seen.push(`${r.method} ${r.url.replace("https://sw.test/api/v1", "")} ${body}`.trim());
        return new Response(r.method === "DELETE" ? null : "{}", {
          status: r.method === "DELETE" ? 204 : 200,
        });
      },
    });
    const s = createHttpAlerts(client);
    await s.alerts("p1");
    await s.history("p1", "a9");
    await s.addRule("p1", { kind: "budget", amount: "5", percent: false });
    await s.changeRule("r1", { enabled: false });
    await s.deleteRule("r1");
    await s.addChannel("p1", { kind: "slack", name: "Ops", url: "https://x.y/z" });
    await s.changeChannel("c1", { new_signing_key: true });
    await s.test("c1");
    await s.deleteChannel("c1");
    expect(seen).toEqual([
      "GET /projects/p1/alerts",
      "GET /projects/p1/alerts/history?before=a9",
      'POST /projects/p1/alerts/rules {"kind":"budget","amount":"5","percent":false}',
      'PATCH /alert-rules/r1 {"enabled":false}',
      "DELETE /alert-rules/r1",
      'POST /projects/p1/alerts/channels {"kind":"slack","name":"Ops","url":"https://x.y/z"}',
      'PATCH /alert-channels/c1 {"new_signing_key":true}',
      "POST /alert-channels/c1/test",
      "DELETE /alert-channels/c1",
    ]);
  });
});

describe("the files for builds", () => {
  it("are those of the guide, with this server's address", () => {
    const guide = readFileSync(
      resolve(process.cwd(), "../../docs/getting-started/pull-requests.md"),
      "utf8",
    );
    const blocks = [...guide.matchAll(/```yaml title=[^\n]*\n([\s\S]*?)```/g)].map((m) => m[1]);
    expect(CI_FILES.map((f) => f.text("https://sw.example.com"))).toEqual(blocks);
    for (const f of CI_FILES) {
      expect(guide).toContain(`title="${f.path}"`);
      expect(f.text("https://my.server")).toContain("https://my.server");
    }
  });
});
