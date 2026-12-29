# Contributing to the catalog

The catalog says what each resource type costs: which parts are billed, how much of each, and which
row of the provider's price list holds the price. When an estimate says `no_cost_model`, the type is
missing here, and you can add it without writing Python.

If a price is there and wrong, start with [Fix a price](fix-a-price.md) instead.

The catalog is YAML under `packages/core/src/stackweight/catalog/data/`. The
[catalog format](../reference/catalog.md) page describes every file. This page shows one change from
start to end, and then the checklist for all of them. Set up the repository first, as
[Contributing](../project/contributing.md) says.

## A first change, from start to end

This follows a small type that is already there, the CloudWatch dashboard, so that you can compare
your steps with the result.

1. Read the provider's pricing page: a dashboard costs 3 dollars a month, and the first three of an
   account are free.

2. Find the price in the price list. Fetch the service and search the file for a word of the usage
   type. A snapshot is a header line and then one price row on each line, so
   [jq](https://jqlang.org/) can read it:

    ```console
    $ uv run stackweight prices fetch aws --region eu-west-1 --service AmazonCloudWatch --out cw.jsonl.gz
    wrote cw.jsonl.gz: 177 aws price rows
    $ zcat cw.jsonl.gz | jq -c 'select(.attributes.usagetype // "" | contains("Dashboards"))
        | [.region, .unit, .usd_per_unit, .attributes.usagetype]'
    ["aws-other","Dashboards","3.0000000000","DashboardsUsageHour-Basic"]
    ["aws-other","Dashboards","3.0000000000","DashboardsUsageHour"]
    ["aws-other","Dashboards","0E-10","Global-DashboardsUsageHour-Basic"]
    ```

    The price is in no region (`aws-other`), and the usage type `DashboardsUsageHour` picks one row.

3. Write the cost model, `aws/costmodels/aws_cloudwatch_dashboard.yaml`:

    ```yaml
    type: aws_cloudwatch_dashboard
    provider: aws
    references:
      - https://aws.amazon.com/cloudwatch/pricing/
    components:
      - id: dashboard
        unit: dashboard-month
        quantity: "1"
        filters_checked: 2026-12-25
        price:
          service: AmazonCloudWatch
          region: aws-other
          filters:
            usagetype_name: DashboardsUsageHour
    ```

4. Check it. A mistake is named with its file and field:

    ```console
    $ uv run stackweight catalog validate
    aws/costmodels/aws_cloudwatch_dashboard.yaml: components.0.id: Field required
    aws/costmodels/aws_cloudwatch_dashboard.yaml: components.0.idd: Extra inputs are not permitted
    2 problem(s) found
    ```

5. Price a stack that has the resource. With this in `dashboard/main.tf`:

    ```hcl
    provider "aws" {
      region = "eu-west-1"
    }

    resource "aws_cloudwatch_dashboard" "ops" {
      dashboard_name = "ops"
      dashboard_body = "{}"
    }
    ```

    ```console
    $ uv run stackweight estimate dashboard --prices cw.jsonl.gz
    RESOURCE                      COMPONENT                                    CATEGORY           QUANTITY  MONTHLY USD
    adjustment.aws                AWS free allowance: CloudWatch 3 dashboards  usage     1 dashboard-month        -3.00
    aws_cloudwatch_dashboard.ops  dashboard                                    fixed     1 dashboard-month         3.00

    Total: 0.00 USD per month
    ...
    ```

    The first line is the free part, from `aws/free_allowances.yaml`. A wrong filter would give
    `price_not_found` with the filters it used.

6. Go through the lists below, for what this small type did not need.

To try a change without touching the shipped files, copy the `data` directory and give the copy with
`--catalog DIRECTORY` to `estimate`, `evaluate`, `load`, `compare` or `access`, and with `--dir` to
`catalog validate`.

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
- If you follow a cost model of the open source project in `THIRD_PARTY_NOTICES.md`, mark your file the
  way that notice describes. It keeps the project's licence.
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
   do, instead of leaving it out. When a resource with none of its charges is free, say why in
   `no_charge`. A charge that a setting switches on needs a rule in `usage_assumptions.yaml`.
6. Add a worked example, see below.
7. Map the type of each other format to it, with the address of its page: CloudFormation in
   `data/cloudformation/`, ARM and Bicep in `data/arm/`
   ([format](../reference/catalog.md#mapping-files)). When an Ansible module creates it, add the
   module to the file of its collection in `data/ansible/`, like the entries there. Tests compare
   every property name with the published schemas; see
   [Check a mapping](../reference/catalog.md#check-a-mapping).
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
uv run stackweight catalog missing --out docs/benchmarks/missing.md
```

`validate` must print `catalog is valid`. Commit the regenerated pages with the
change. The lists of a provider's resource types that the second page is compared with are renewed in a
checkout of the provider, with `git log -1 --format='%h %cs' | python PATH_TO_STACKWEIGHT/tools/provider_types.py .`.

| When this fails | Do this |
| --- | --- |
| `usage key K has no usage mapping for T and is not in manual_usage_keys.yaml` | Step 4 above |
| A realism case is off | Compare the quantity, then the unit price, with the page. The message lists both |
| The coverage page or the page What is missing differs in CI | Run the last two commands and commit the files |

A price that comes from a page and not from a price list, as for Cloudflare or Supabase, is found by
rules in the platform's `prices.yaml`. `uv run stackweight prices check-pages cloudflare` reads the
pages and lists what those rules no longer find.
