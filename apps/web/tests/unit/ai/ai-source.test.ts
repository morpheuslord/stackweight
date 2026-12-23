import { describe, expect, it } from "vitest";
import { createHttpAiSource, createMockAiSource } from "@/lib/api/ai-source";
import { createApiClient } from "@/lib/api/client";
import { baseline } from "../../fixtures";

const BASE = "http://stackweight.test";

function recorder(answer: (req: Request) => Response) {
  const seen: Request[] = [];
  return {
    seen,
    fetch: (req: Request) => {
      seen.push(req.clone());
      return Promise.resolve(answer(req));
    },
  };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function source(r: ReturnType<typeof recorder>) {
  return createHttpAiSource(() =>
    createApiClient({ baseUrl: BASE, fetch: r.fetch, cookies: () => "sw_csrf=t" }),
  );
}

describe("AI source over HTTP", () => {
  it("saves settings with PUT /admin/ai and the CSRF header", async () => {
    const r = recorder(() => json({ provider: "openai", api_key_set: true }));
    await source(r).saveSettings({ provider: "openai", model: "gpt-x", api_key: "sk-1234" });
    const req = r.seen[0];
    if (!req) throw new Error("no request");
    expect(req.method).toBe("PUT");
    expect(new URL(req.url).pathname).toBe("/api/v1/admin/ai");
    expect(req.headers.get("X-CSRF-Token")).toBe("t");
    expect(await req.json()).toEqual({
      provider: "openai",
      model: "gpt-x",
      api_key: "sk-1234",
      clear_api_key: false,
    });
  });

  it("lists models and sends explanations with the scenario spec", async () => {
    const r = recorder((req) =>
      new URL(req.url).pathname.endsWith("/models")
        ? json({ models: ["a", "b"] })
        : json({ text: "ok", provider: "ollama" }),
    );
    const src = source(r);
    expect(await src.models("ollama", undefined, "http://ollama:11434")).toEqual(["a", "b"]);
    await src.explain("scan_1", {
      topic: "cost",
      input: baseline,
      address: "aws_db_instance.main",
    });
    const [models, explain] = r.seen;
    if (!models || !explain) throw new Error("missing requests");
    expect(await models.json()).toEqual({
      provider: "ollama",
      api_key: null,
      base_url: "http://ollama:11434",
    });
    expect(new URL(explain.url).pathname).toBe("/api/v1/scans/scan_1/explain");
    const body = (await explain.json()) as Record<string, unknown>;
    expect(body.topic).toBe("cost");
    expect(body.address).toBe("aws_db_instance.main");
    expect(body.scenario).toHaveProperty("load_inputs");
    expect(body.scenario).toHaveProperty("overrides");
  });
});

describe("mock AI source", () => {
  it("never returns the key, only its last four characters", async () => {
    const src = createMockAiSource();
    const saved = await src.saveSettings({
      provider: "anthropic",
      model: "m",
      api_key: "sk-ant-secret-ABCD",
    });
    expect(saved.api_key_last4).toBe("ABCD");
    expect(JSON.stringify(saved)).not.toContain("secret");
    expect(saved.egress_host).toBe("api.anthropic.com");
  });

  it("refuses explanations once the instance turns them off", async () => {
    const src = createMockAiSource();
    expect((await src.status("s")).available).toBe(true);
    await src.saveSettings({ enabled: false });
    const status = await src.status("s");
    expect(status.available).toBe(false);
    expect(status.message).toMatch(/Admin settings/);
    await expect(src.explain("s", { topic: "load", input: baseline })).rejects.toThrow();
  });
});
