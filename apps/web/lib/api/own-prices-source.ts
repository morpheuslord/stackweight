/** The prices that people enter for a project, and those of every project for administrators. */
import { MOCK_MODE } from "../env";
import { type JsonClient, jsonClient } from "./json-client";
import { mockOwnPricesSource } from "./mock-own-prices";
import type { LibraryOwnPrice, OwnPrice, OwnPriceIn } from "./types";

export interface OwnPricesSource {
  list(projectId: string): Promise<OwnPrice[]>;
  /** Refused with 409 when the type, charge and region have one already. */
  add(projectId: string, price: OwnPriceIn): Promise<OwnPrice>;
  change(projectId: string, priceId: string, price: OwnPriceIn): Promise<OwnPrice>;
  remove(projectId: string, priceId: string): Promise<void>;
  /** Those of every project; the last three are for instance administrators. */
  all(): Promise<LibraryOwnPrice[]>;
  changeAny(projectId: string, priceId: string, price: OwnPriceIn): Promise<void>;
  removeAny(projectId: string, priceId: string): Promise<void>;
}

const enc = encodeURIComponent;

export function createHttpOwnPrices(client: JsonClient): OwnPricesSource {
  const call = async <T>(
    method: "GET" | "POST" | "PUT" | "DELETE",
    path: string,
    body?: OwnPriceIn,
  ): Promise<T> => (await client.send(method, path, body ? { body } : {})).data as T;
  const home = (projectId: string) => `/projects/${enc(projectId)}/own-prices`;
  const any = (projectId: string, id: string) => `/pricing/own/${enc(projectId)}/${enc(id)}`;
  return {
    list: (projectId) => call("GET", home(projectId)),
    add: (projectId, price) => call("POST", home(projectId), price),
    change: (projectId, id, price) => call("PUT", `${home(projectId)}/${enc(id)}`, price),
    remove: async (projectId, id) => {
      await call("DELETE", `${home(projectId)}/${enc(id)}`);
    },
    all: () => call("GET", "/pricing/own"),
    changeAny: async (projectId, id, price) => {
      await call("PUT", any(projectId, id), price);
    },
    removeAny: async (projectId, id) => {
      await call("DELETE", any(projectId, id));
    },
  };
}

let http: OwnPricesSource | null = null;

/** Mock mode answers from memory; otherwise the server does. */
export const ownPrices: OwnPricesSource = MOCK_MODE
  ? mockOwnPricesSource
  : new Proxy({} as OwnPricesSource, {
      get: (_t, name) => Reflect.get((http ??= createHttpOwnPrices(jsonClient())), name) as unknown,
    });
