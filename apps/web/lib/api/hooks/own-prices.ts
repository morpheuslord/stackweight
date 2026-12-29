import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { ownPrices } from "../own-prices-source";
import type { OwnPriceIn } from "../types";

const ok = {
  project: (projectId: string) => ["own-prices", projectId] as const,
  all: ["own-prices", "all"] as const,
};

/** The parts of a scan that hold prices; its files and environments do not change with them. */
const PRICED = new Set(["evaluate", "sweep", "compare", "unknowns", "class-suggestion"]);

/** The server works the newest scans out again, so everything that shows a cost is read again. */
function costsChanged(client: QueryClient, projectId: string): Promise<unknown> {
  return Promise.all([
    client.invalidateQueries({ queryKey: ["own-prices"] }),
    client.invalidateQueries({
      predicate: ({ queryKey: [root, , part] }) =>
        root === "scans" && typeof part === "string" && PRICED.has(part),
    }),
    client.invalidateQueries({ queryKey: ["projects", projectId] }),
    client.invalidateQueries({ queryKey: ["orgs"] }),
  ]);
}

export function useOwnPrices(projectId: string, enabled = true) {
  return useQuery({
    queryKey: ok.project(projectId),
    queryFn: () => ownPrices.list(projectId),
    enabled: enabled && projectId !== "",
  });
}

/** The own prices of every project, for instance administrators. */
export function useAllOwnPrices() {
  return useQuery({ queryKey: ok.all, queryFn: () => ownPrices.all() });
}

/** Adds a price, or changes the one with `id`. `admin` goes through the price library. */
export function useSaveOwnPrice(projectId: string, admin = false) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, price }: { id: string | null; price: OwnPriceIn }) => {
      if (!id) await ownPrices.add(projectId, price);
      else if (admin) await ownPrices.changeAny(projectId, id, price);
      else await ownPrices.change(projectId, id, price);
    },
    onSuccess: () => {
      void costsChanged(client, projectId);
    },
  });
}

export function useRemoveOwnPrice(projectId: string, admin = false) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      admin ? ownPrices.removeAny(projectId, id) : ownPrices.remove(projectId, id),
    onSuccess: () => {
      void costsChanged(client, projectId);
    },
  });
}
