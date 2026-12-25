import { describe, expect, it } from "vitest";
import openapi from "@/lib/api/openapi.json";
import {
  isPriced,
  PLATFORMS,
  PRICED_PROVIDERS,
  PROVIDER_NAMES,
  providerLabel,
  providerOfAddress,
  providerOfType,
  shortType,
} from "@/lib/providers";

describe("providers", () => {
  it("lists every provider the server names, in its order", () => {
    const { schemas } = openapi.components;
    expect(PROVIDER_NAMES).toEqual(schemas.ProviderName.enum);
    expect(PRICED_PROVIDERS).toEqual(schemas.PricedProvider.enum);
  });

  it("finds the provider of a type and of an address", () => {
    expect(providerOfType("vercel_project")).toBe("vercel");
    expect(providerOfType("random_pet")).toBeNull();
    expect(providerOfAddress('module.net.aws_lb.edge["a"]')).toBe("aws");
    expect(providerOfAddress("infra/prod:aws_lb.edge")).toBe("aws");
    expect(providerOfAddress("cloudformation.net/vpc.yaml:aws_vpc.Main")).toBe("aws");
    expect(providerOfAddress("cdk.aws_instance.Shop/Api/Server0")).toBe("aws");
    expect(providerOfAddress("adjustment.mongodbatlas")).toBe("mongodbatlas");
    expect(providerOfAddress("adjustment.other")).toBeNull();
    expect(providerOfAddress("service.payments")).toBe("outside");
    expect(providerOfAddress("null_resource.x")).toBeNull();
  });

  it("names providers and shortens types for people", () => {
    expect(providerLabel("gcp")).toBe("Google Cloud");
    expect(providerLabel("oracle")).toBe("oracle");
    expect(shortType("mongodbatlas_cluster")).toBe("cluster");
    expect(shortType("random_pet")).toBe("random_pet");
    expect(isPriced("snowflake")).toBe(false);
    expect(PLATFORMS.cloudflare.kind).toBe("edge");
  });
});
