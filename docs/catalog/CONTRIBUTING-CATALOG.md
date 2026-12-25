# Contributing to the catalog

The catalog is YAML under `packages/core/src/stackweight/catalog/data/`. The
[catalog format](../reference/catalog.md) page describes every file. This page is the
checklist for a change.

## Rules

- Write from the provider's own pages. Every cost model lists the pricing pages it was written
  from in `references`, and every rule has a `reference`.
- Never write a price, a capacity or a benchmark number into a catalog file. Prices come from
  price snapshots through the `price` selector. Numbers the provider documents as part of how
  a charge is measured (730 hours a month, 25 new connections per load balancer capacity
  unit, disk size tiers) are fine, with the page that documents them.
- When the code cannot show a value, use a default with `source: assumed` and a `reason`, or
  leave it unknown. Never guess silently.
- Price each charge in one place: a declared resource's charge in its cost model, an implied
  charge in a hidden-cost rule, a per-byte charge between resources in a `flow` rule.
- If you follow an Infracost cost model, say so in the file's header comment and set
  `derived_from_infracost: true`. `THIRD_PARTY_NOTICES.md` keeps Infracost's licence notice.
- After checking a component's filters against a live price snapshot, set `filters_checked`
  to the date you checked.

## Adding a resource type

1. Add `costmodels/<type>.yaml`, or add the type to `free.yaml` when it has no charge of its
   own.
2. Add provider defaults for attributes the cost model reads that the code may leave out.
3. Add edge rules for attributes that place the resource in a subnet, network or security
   group.
4. For every usage key, add a usage mapping for the type or an entry in
   `manual_usage_keys.yaml`. A component that reads a figure only some stacks have (data a
   CDN sends to the origin) lists it in `usage_keys` with `skip_without_usage: true`, so it
   is left out rather than unpriced; a figure read with `has()` goes in
   `optional_usage_keys`.
5. For an Azure type, map the resource type of ARM templates to it in `data/arm/`
   ([format](../reference/catalog.md#azure-resource-type-mappings)) with the address of its
   page. A test compares every property name with the published schemas; a new path also needs
   its names in `packages/core/tests/parsers/azure/schema_names.jsonl`.
6. Run the checks below.

Catalog files hold price selectors, never prices. The one exception is `plans.yaml`: flat-rate
plans are in no price list, so each plan keeps its published monthly price, its limits per
usage key, the components it replaces and its source page. The estimate shows a plan only
as an alternative next to the total.

## Checks

```bash
uv run stackweight catalog validate
uv run pytest packages/core/tests/catalog packages/core/tests/parsers/azure/test_mappings.py
uv run stackweight catalog coverage --out docs/catalog/coverage.md
```

`validate` must print `catalog is valid`. Commit the regenerated coverage page with the
change.
