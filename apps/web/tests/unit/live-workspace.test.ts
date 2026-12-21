// @vitest-environment node
/**
 * Runs the scan and workspace half of the HTTP source against a real server: upload with
 * progress events, scan list, graph, unknowns, evaluation, scenarios with If-Match and the
 * conflict answer, compare and export. Skipped unless STACKWEIGHT_LIVE_API names a server
 * with a superadmin and a running worker; see docs/getting-started/web.md. It creates a new
 * organisation and project on every run, so point it at a throwaway database.
 */
import { describe, expect, it } from "vitest";
import { ScenarioConflictError } from "@/lib/api/errors";
import type { UploadProgress } from "@/lib/api/types";
import { ADMIN_EMAIL, ADMIN_PASSWORD, BASE, liveSession, stackArchive } from "../live";

describe.skipIf(!BASE)("live server workspace", () => {
  it("uploads a stack and works with its scenarios", { timeout: 120_000 }, async () => {
    const api = liveSession();
    await api.login(ADMIN_EMAIL, ADMIN_PASSWORD);
    const slug = `ws-${String(Date.now()).slice(-6)}`;
    const org = await api.createOrg("Workspace check", slug);
    const project = await api.createProject(org.id, "Dating app", "dating-app");

    const archive = stackArchive();
    const seen: UploadProgress[] = [];
    const done = await api.upload(project.id, archive, (p) => seen.push(structuredClone(p)));
    expect(done.stages.every((s) => s.state === "done")).toBe(true);
    expect(seen.length).toBeGreaterThan(2);
    const scanId = done.scan_id ?? "";

    const scans = await api.scans(project.id);
    expect(scans[0]).toMatchObject({ id: scanId, number: 1, status: "done" });
    expect((await api.project(slug, "dating-app")).latest_scan?.id).toBe(scanId);

    const graph = await api.graph(scanId);
    expect(graph.resources.length).toBeGreaterThan(5);
    const unknowns = await api.unknowns(scanId);
    expect(Array.isArray(unknowns.items)).toBe(true);

    const [baseline] = await api.scenarios(scanId);
    if (!baseline) throw new Error("no baseline scenario");
    expect(baseline.is_baseline).toBe(true);
    const evaluation = await api.evaluate(scanId, baseline.id, baseline);
    expect(evaluation.estimate.coverage.total).toBeGreaterThan(0);

    const first = graph.resources.find((r) => !r.free) ?? graph.resources[0];
    if (!first) throw new Error("no resources");
    const edited = {
      ...baseline,
      name: "Without one resource",
      toggles: { [first.address]: false },
    };
    const created = await api.createScenario(scanId, edited.name, edited);
    expect(created.version).toBe("1");

    // Someone saves first; the stale save gets the server's copy back.
    const theirs = await api.saveScenario(created, { ...created, name: "Theirs" });
    expect(theirs.version).toBe("2");
    const conflict = await api.saveScenario(created, created).catch((e: unknown) => e);
    expect(conflict).toBeInstanceOf(ScenarioConflictError);
    expect((conflict as ScenarioConflictError).current.name).toBe("Theirs");
    const mine = await api.saveScenario({ ...created, version: theirs.version }, created);
    expect(mine.version).toBe("3");

    const comparison = await api.compare(scanId, baseline, mine);
    expect(comparison.base.scenario_id).toBe(baseline.id);
    const csv = await (await api.exportScenario(mine.id, "csv")).text();
    expect(csv.split("\n")[0]).toContain("address,type,component");
    const json = JSON.parse(await (await api.exportScenario(mine.id, "json")).text()) as {
      scenario: { id: string };
    };
    expect(json.scenario.id).toBe(mine.id);

    await api.deleteScenario(mine.id);
    expect((await api.scenarios(scanId)).some((s) => s.id === mine.id)).toBe(false);
  });
});
