import { describe, expect, it } from "vitest";
import { createApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { FIRST_SET_NAME, pickSet, STARTER_DEFINITIONS } from "@/lib/api/http-definitions";
import { createHttpSource } from "@/lib/api/http-source";
import type { Schema } from "@/lib/api/types";
import { fakeServer, ORG } from "./fake-server";

type Routes = Parameters<typeof fakeServer>[0];

function source(routes: Routes) {
  const server = fakeServer(routes);
  const api = createHttpSource(
    createApiClient({
      baseUrl: "http://stackweight.test",
      fetch: server.fetch,
      cookies: () => "sw_csrf=tok",
    }),
  );
  return { api, requests: server.requests };
}

function project(defaultSet: string | null) {
  return {
    id: "prj-1",
    org_id: ORG.id,
    slug: "shop",
    name: "Shop",
    created_at: "2026-12-01T00:00:00Z",
    settings: { retain_uploads: false, default_definition_set_id: defaultSet },
    my_permissions: ["project.read", "definitions.write"],
  };
}

function setOut(id: string, updated: string, versions: number[]): Schema<"DefinitionSetOut"> {
  const top = Math.max(...versions);
  return {
    id,
    project_id: "prj-1",
    name: `Set ${id}`,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: updated,
    latest: {
      id: `${id}-v${String(top)}`,
      set_id: id,
      version: top,
      created_at: updated,
      created_by: "usr-1",
      source_yaml: `# ${id} v${String(top)}\n`,
      warnings: [],
    },
    versions: versions.map((v) => ({
      id: `${id}-v${String(v)}`,
      version: v,
      created_at: updated,
      created_by: "usr-1",
    })),
  };
}

const OLD = setOut("ds-old", "2026-12-02T00:00:00Z", [1]);
const NEW = setOut("ds-new", "2026-12-10T00:00:00Z", [1, 2]);

import { providerOfType } from "@/lib/providers";

describe("definition sets", () => {
  it("opens the project's default set", async () => {
    const { api } = source({
      "GET /api/v1/projects/prj-1": { body: project("ds-old") },
      "GET /api/v1/projects/prj-1/definition-sets": { body: [NEW, OLD] },
    });
    const set = await api.definitionSet("prj-1");
    expect(set).toMatchObject({ id: "ds-old", source_yaml: "# ds-old v1\n" });
  });

  it("opens the most recently changed set without a default, newest version first", async () => {
    const { api } = source({
      "GET /api/v1/projects/prj-1": { body: project(null) },
      "GET /api/v1/projects/prj-1/definition-sets": { body: [OLD, NEW] },
    });
    const set = await api.definitionSet("prj-1");
    expect(set.id).toBe("ds-new");
    expect(set.versions.map((v) => v.version)).toEqual([2, 1]);
    expect(set.versions[0]?.created_by).toBeNull();
    expect(pickSet([], "ds-old")).toBeNull();
  });

  it("gives an empty unsaved set when the project has none, and creates it on save", async () => {
    const { api, requests } = source({
      "GET /api/v1/projects/prj-1": { body: project(null) },
      "GET /api/v1/projects/prj-1/definition-sets": { body: [] },
      "POST /api/v1/projects/prj-1/definition-sets": { status: 201, body: OLD },
    });
    const set = await api.definitionSet("prj-1");
    expect(set).toMatchObject({ id: "", versions: [], source_yaml: STARTER_DEFINITIONS });
    // A new set starts valid: the schema requires `version`.
    expect(STARTER_DEFINITIONS).toMatch(/^version: 1$/m);
    const saved = await api.saveDefinitions("prj-1", set.id, "version: 1\n");
    expect(saved.id).toBe("ds-old");
    expect(requests.at(-1)?.body).toEqual({ name: FIRST_SET_NAME, source_yaml: "version: 1\n" });
  });

  it("saves the next version of an existing set", async () => {
    const { api, requests } = source({
      "PUT /api/v1/definition-sets/ds-new": {
        body: setOut("ds-new", "2026-12-11T00:00:00Z", [1, 2, 3]),
      },
    });
    const saved = await api.saveDefinitions("prj-1", "ds-new", "version: 1\n");
    expect(saved.versions[0]?.version).toBe(3);
    expect(requests[0]?.headers.get("X-CSRF-Token")).toBe("tok");
    expect(requests[0]?.body).toEqual({ source_yaml: "version: 1\n" });
    expect(requests[0]?.headers.get("If-Match")).toBeNull();
    await api.saveDefinitions("prj-1", "ds-new", "version: 1\n", undefined, 2);
    expect(requests[1]?.headers.get("If-Match")).toBe('"2"');
  });

  it("turns a save with errors into an ApiError", async () => {
    const { api } = source({
      "PUT /api/v1/definition-sets/ds-new": {
        status: 422,
        body: {
          type: "about:blank",
          title: "Invalid definitions",
          status: 422,
          code: "invalid_definitions",
          diagnostics: [{ level: "error", path: "actions.a.rate", message: "bad" }],
        },
      },
    });
    await expect(api.saveDefinitions("prj-1", "ds-new", "x")).rejects.toBeInstanceOf(ApiError);
  });

  it("validates against a scan and maps levels to severities", async () => {
    const { api, requests } = source({
      "POST /api/v1/definition-sets/validate": {
        body: {
          valid: true,
          diagnostics: [{ level: "warning", path: "relations[0].to", message: "no match" }],
        },
      },
    });
    const out = await api.validateDefinitions("version: 1\n", "scan-1");
    expect(out).toEqual([{ path: "relations[0].to", severity: "warning", message: "no match" }]);
    expect(requests[0]?.body).toEqual({ source_yaml: "version: 1\n", scan_id: "scan-1" });
  });
});

describe("catalog options", () => {
  it("asks for the type's provider and returns the values", async () => {
    const { api, requests } = source({
      "GET /api/v1/catalog/options": {
        body: {
          provider: "aws",
          type: "aws_db_instance",
          attribute: "instance_class",
          region: null,
          values: ["db.m6g.large", "db.r6g.large"],
          snapshot_id: "snap-1",
          reason: null,
          truncated: false,
        },
      },
    });
    expect(await api.catalogOptions("aws_db_instance", "instance_class")).toEqual([
      "db.m6g.large",
      "db.r6g.large",
    ]);
    const query = new URLSearchParams(requests[0]?.search);
    expect(query.get("provider")).toBe("aws");
    expect(query.get("type")).toBe("aws_db_instance");
  });

  it("has no options for a type of an unknown provider", async () => {
    const { api, requests } = source({});
    expect(await api.catalogOptions("random_pet", "image")).toEqual([]);
    expect(requests).toHaveLength(0);
    expect(providerOfType("azurerm_linux_virtual_machine")).toBe("azure");
    expect(providerOfType("google_compute_instance")).toBe("gcp");
  });
});
