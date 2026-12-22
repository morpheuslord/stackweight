/**
 * Definition sets and catalog options over HTTP.
 *
 * The editor shows one set per project: the project's default set
 * (`settings.default_definition_set_id`), otherwise the most recently changed one, which is
 * the set evaluations use when the project has only one. A project without a set gets an
 * empty, unsaved set (`id` is empty), and its first save creates it.
 */
import { unwrap, type ApiClient } from "./client";
import type { ApiSource } from "./source";
import type { DefinitionSet, Diagnostic, Schema } from "./types";

type SetOut = Schema<"DefinitionSetOut">;
type ServerDiagnostic = Schema<"Diagnostic">;

/**
 * What a new definition set starts with: a valid document (the schema requires `version`)
 * with one driver and a commented example to copy.
 */
export const STARTER_DEFINITIONS = `# Load definitions: what your business does, what each action costs the infrastructure,
# and which resource handles it. Uncomment the example below and rename things to match
# your stack, or add drivers and actions with the form.
version: 1
drivers:
  users: {kind: count, value: 1000}
  # orders_per_user: {kind: rate, value: 2, per: users, every: day}
actions: {}
  # place_order:
  #   rate: "drivers.orders_per_user * drivers.users"
  #   ops: {api_request: 1, db_write: 1}
relations: []
  # - {op: api_request, to: aws_lb.edge}
  # - {op: db_write, to: aws_db_instance.primary}
`;

/** The name a project's first definition set is saved under. */
export const FIRST_SET_NAME = "Load definitions";

export function toDiagnostic(d: ServerDiagnostic): Diagnostic {
  return { path: d.path, severity: d.level, message: d.message };
}

/** The server's set as the editor's, newest version first. */
export function toDefinitionSet(s: SetOut): DefinitionSet {
  return {
    id: s.id,
    name: s.name,
    description: "",
    versions: [...s.versions]
      .sort((a, b) => b.version - a.version)
      .map((v) => ({
        id: v.id,
        version: v.version,
        created_at: v.created_at,
        created_by: null,
      })),
    source_yaml: s.latest?.source_yaml.trim() ? s.latest.source_yaml : STARTER_DEFINITIONS,
  };
}

/** A project's empty set before its first save. */
export function unsavedSet(): DefinitionSet {
  return {
    id: "",
    name: FIRST_SET_NAME,
    description: "",
    versions: [],
    source_yaml: STARTER_DEFINITIONS,
  };
}

/** The set the editor opens: the default, else the most recently changed. */
export function pickSet(sets: SetOut[], defaultId: string | null | undefined): SetOut | null {
  const chosen = defaultId ? sets.find((s) => s.id === defaultId) : undefined;
  if (chosen) return chosen;
  return [...sets].sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0] ?? null;
}

const PROVIDER_PREFIXES: [string, "aws" | "azure" | "gcp"][] = [
  ["aws_", "aws"],
  ["azurerm_", "azure"],
  ["google_", "gcp"],
];

/** The provider a resource type belongs to, from its prefix. */
export function providerOf(type: string): "aws" | "azure" | "gcp" | null {
  return PROVIDER_PREFIXES.find(([prefix]) => type.startsWith(prefix))?.[1] ?? null;
}

export function createDefinitionsSource(
  client: ApiClient,
): Pick<ApiSource, "catalogOptions" | "definitionSet" | "validateDefinitions" | "saveDefinitions"> {
  return {
    catalogOptions: async (type, attribute) => {
      const provider = providerOf(type);
      if (!provider) return [];
      const out = await unwrap(
        client.GET("/api/v1/catalog/options", {
          params: { query: { provider, type, attribute } },
        }),
      );
      return out.values;
    },

    definitionSet: async (projectId) => {
      const path = { params: { path: { project_id: projectId } } };
      const [project, sets] = await Promise.all([
        unwrap(client.GET("/api/v1/projects/{project_id}", path)),
        unwrap(client.GET("/api/v1/projects/{project_id}/definition-sets", path)),
      ]);
      const set = pickSet(sets, project.settings.default_definition_set_id);
      return set ? toDefinitionSet(set) : unsavedSet();
    },

    validateDefinitions: async (yaml, scanId) => {
      const out = await unwrap(
        client.POST("/api/v1/definition-sets/validate", {
          body: { source_yaml: yaml, scan_id: scanId ?? null },
        }),
      );
      return out.diagnostics.map(toDiagnostic);
    },

    saveDefinitions: async (projectId, setId, yaml) =>
      toDefinitionSet(
        await unwrap(
          setId
            ? client.PUT("/api/v1/definition-sets/{set_id}", {
                params: { path: { set_id: setId } },
                body: { source_yaml: yaml },
              })
            : client.POST("/api/v1/projects/{project_id}/definition-sets", {
                params: { path: { project_id: projectId } },
                body: { name: FIRST_SET_NAME, source_yaml: yaml },
              }),
        ),
      ),
  };
}
