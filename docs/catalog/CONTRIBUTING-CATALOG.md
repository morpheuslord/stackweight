# Contributing to the catalog

The catalog is YAML under `packages/core/src/stackweight/catalog/data/`. The
[catalog format](../reference/catalog.md) page describes every file. This page is the
checklist for a change.

## Rules

- Write from the provider's own pages. Every cost model lists the pricing pages it was written
  from in `references`, and every rule has a `reference`.
- Never write a price, a capacity or a benchmark number into a catalog file. Prices come from
  price snapshots through the `price` selector. Numbers the provider documents as part of how
  a charge is measured (25 new connections per load balancer capacity unit, disk size tiers) are
  fine, with the page that documents them. Write hourly quantities with `month_hours`, never
  with 730.
- When the code cannot show a value, use a default with `source: assumed` and a `reason`, or
  leave it unknown. Never guess silently.
- Price each charge in one place: a declared resource's charge in its cost model, an implied
  charge in a hidden-cost rule, a per-byte charge between resources in a `flow` rule.
- If you follow a cost model of the open source project in `THIRD_PARTY_NOTICES.md`, say so in the
  file's header comment and set `derived_from_infracost: true`. That file keeps the licence notice.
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
5. When a shape of the type has no public price, add a `gaps` entry that says what the person can
   do, instead of leaving it out.
6. Add a worked example, see below.
7. Map the type of each template format to it, with the address of its page: CloudFormation in
   `data/cloudformation/`, ARM and Bicep in `data/arm/`
   ([format](../reference/catalog.md#mapping-files)). Tests compare every property name with the
   published schemas; see [Check a mapping](../reference/catalog.md#check-a-mapping).
8. Run the checks below.

## Adding a worked example

Most pricing pages print an example with its total. Copy it into
`packages/core/tests/realism/cases/<provider>.yaml`:

```yaml
- id: msk-express-m7g
  source: https://aws.amazon.com/msk/pricing/
  read: '2026-12-25'
  says: Three express.m7g.large brokers for 31 days (910.66), 1 TB written (10) and kept (100).
  stack:
    aws_msk_cluster.k:
      number_of_broker_nodes: 3
      broker_node_group_info: [{instance_type: express.m7g.large}]
  usage:
    aws_msk_cluster.k: {received_bytes_per_month: 1073741824000, stored_bytes: 1073741824000}
  adjustments: {month_hours: 744, free_allowances: false}
  expect: {total: '1020.66'}
```

`expect` takes a `total`, a cost per component (`lines`) or a quantity per component
(`quantities`), each within 1% of the page. Add the price rows the case needs to
`packages/core/tests/realism/prices/<provider>.jsonl`, copied from a snapshot. If the page has no
example, work one out by hand and say so in `says`. When the estimate does not match the page,
fix the cost model or the engine, not the case.

Catalog files hold price selectors, never prices. The one exception is `plans.yaml`: flat-rate
plans are in no price list, so each plan keeps its published monthly price, its limits per
usage key, the components it replaces and its source page. The estimate shows a plan only
as an alternative next to the total.

## Checks

```bash
uv run stackweight catalog validate
uv run pytest packages/core/tests/catalog packages/core/tests/realism
uv run pytest packages/core/tests/parsers -k test_mappings
uv run stackweight catalog coverage --out docs/catalog/coverage.md
```

`validate` must print `catalog is valid`. Commit the regenerated coverage page with the
change.
