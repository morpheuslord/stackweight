/** Own prices in memory for mock mode, with the server's refusals. */
import {
  mockOwnPriceProjects,
  mockOwnPrices,
  nextOwnPriceId,
  setMockOwnPrices,
} from "../mocks/own-prices";
import { mockMe, mockProjects } from "../mocks/projects";
import { now } from "../now";
import { delay, problem } from "./mock-account";
import type { OwnPricesSource } from "./own-prices-source";
import type { OwnPrice, OwnPriceIn } from "./types";

/** The project, when the mock user may change its settings. */
function mayChange(projectId: string): void {
  const project = mockProjects.find((p) => p.id === projectId);
  if (!project) throw problem(404, "Not Found", "The project was not found.");
  if (!project.my_permissions.includes("project.settings.update"))
    throw problem(403, "Forbidden", "Your role does not allow this action on the project.");
}

function save(projectId: string, id: string | null, price: OwnPriceIn): OwnPrice {
  const all = mockOwnPrices(projectId);
  if (id && !all.some((p) => p.id === id))
    throw problem(404, "Not Found", "The price was not found.");
  const same = all.some(
    (p) =>
      p.id !== id &&
      p.type === price.type &&
      p.component === price.component &&
      p.region === price.region,
  );
  if (same)
    throw problem(
      409,
      "Conflict",
      "The project has a price for this charge and region already. Change that one instead.",
      "own_price_exists",
    );
  const saved: OwnPrice = {
    ...price,
    id: id ?? nextOwnPriceId(),
    entered_by: mockMe.email,
    entered_on: now().toISOString().slice(0, 10),
  };
  setMockOwnPrices(projectId, id ? all.map((p) => (p.id === id ? saved : p)) : [...all, saved]);
  return saved;
}

function drop(projectId: string, id: string): void {
  setMockOwnPrices(
    projectId,
    mockOwnPrices(projectId).filter((p) => p.id !== id),
  );
}

export const mockOwnPricesSource: OwnPricesSource = {
  list: (projectId) => delay(structuredClone(mockOwnPrices(projectId))),
  add: async (projectId, price) => {
    await delay(null);
    mayChange(projectId);
    return save(projectId, null, price);
  },
  change: async (projectId, id, price) => {
    await delay(null);
    mayChange(projectId);
    return save(projectId, id, price);
  },
  remove: async (projectId, id) => {
    await delay(null);
    mayChange(projectId);
    drop(projectId, id);
  },
  all: () =>
    delay(
      mockOwnPriceProjects().flatMap((projectId) => {
        const project = mockProjects.find((p) => p.id === projectId);
        return structuredClone(mockOwnPrices(projectId)).map((p) => ({
          ...p,
          project_id: projectId,
          project_name: project?.name ?? projectId,
          organisation: mockMe.orgs.find((o) => o.id === project?.org_id)?.name ?? "",
        }));
      }),
    ),
  changeAny: async (projectId, id, price) => {
    await delay(null);
    save(projectId, id, price);
  },
  removeAny: async (projectId, id) => {
    await delay(null);
    drop(projectId, id);
  },
};
