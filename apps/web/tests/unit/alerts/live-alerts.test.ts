// @vitest-environment node
/**
 * Alerts against a real server: rules, places, a test that can't arrive, and the history.
 * Skipped unless STACKWEIGHT_LIVE_API names a server with a superadmin, as in live-server.test.ts.
 * Nothing leaves the machine: names under .invalid never resolve.
 */
import { describe, expect, it } from "vitest";
import { createHttpAlerts } from "@/lib/api/alerts-source";
import { createApiClient } from "@/lib/api/client";
import { createHttpSource } from "@/lib/api/http-source";
import { createJsonClient } from "@/lib/api/json-client";
import { ADMIN_EMAIL, ADMIN_PASSWORD, BASE } from "../../live";

function session() {
  const jar = new Map<string, string>();
  const cookies = () => [...jar].map(([k, v]) => `${k}=${v}`).join("; ");
  const fetchFn = async (req: Request) => {
    const headers = new Headers(req.headers);
    if (jar.size) headers.set("cookie", cookies());
    const res = await fetch(new Request(req, { headers }));
    for (const c of res.headers.getSetCookie()) {
      const [k, ...v] = (c.split(";")[0] ?? "").split("=");
      if (k) jar.set(k, v.join("=").replace(/^"|"$/g, ""));
    }
    return res;
  };
  const options = { baseUrl: BASE, fetch: fetchFn, cookies };
  return {
    api: createHttpSource(createApiClient(options)),
    alerts: createHttpAlerts(createJsonClient(options)),
  };
}

describe.skipIf(!BASE)("alerts on a live server", () => {
  it("sets them up, tests one and reads them back", async () => {
    const { api, alerts } = session();
    await api.login(ADMIN_EMAIL, ADMIN_PASSWORD);
    const slug = `alerts-${String(Date.now())}`;
    const org = await api.createOrg(slug, slug);
    const project = await api.createProject(org.id, "Shop", "shop");

    const rule = await alerts.addRule(project.id, {
      kind: "budget",
      amount: "1400.50",
      percent: false,
    });
    expect(rule).toMatchObject({ amount: "1400.5", enabled: true, open_since: null });
    expect((await alerts.changeRule(rule.id, { enabled: false })).enabled).toBe(false);

    const url = "https://127.0.0.1/hook";
    await expect(
      alerts.addChannel(project.id, { kind: "webhook", name: "Pager", url }),
    ).rejects.toThrow(/private network/);
    const saved = await alerts.addChannel(project.id, {
      kind: "webhook",
      name: "Pager",
      url: "https://alerts.invalid/s3cr3t",
    });
    expect(saved.signing_key).toMatch(/^whsec_/);
    const tried = await alerts.test(saved.channel.id);
    expect(tried.map((d) => [d.status, d.error])).toEqual([
      ["failed", "The host name was not found."],
    ]);

    const now = await alerts.alerts(project.id);
    expect(now).toMatchObject({ can_change: true });
    expect(now.channels?.map((c) => c.host)).toEqual(["alerts.invalid"]);
    expect(JSON.stringify(now)).not.toContain("s3cr3t");
    expect(await alerts.history(project.id)).toEqual({ alerts: [], next: null });
    await alerts.deleteChannel(saved.channel.id);
    await alerts.deleteRule(rule.id);
    expect(await alerts.alerts(project.id)).toMatchObject({ rules: [], channels: [] });
  });
});
