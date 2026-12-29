# Python API reference

The command line is made of these functions. Use them to put an estimate or a load check in a program
of your own: a report, a test, a notebook. For everything else, the
[command line](cli.md) with `--format json` is simpler and changes less.

This page lists the stable entry points in the current version. Everything else under `stackweight`
may change between releases.

## From a stack to a price

This is what `stackweight evaluate` does. It reads a stack, puts a load on it and prints what it
costs, what is not priced and what is full first. `aws.jsonl.gz` is a file from
[`stackweight prices fetch`](../getting-started/estimate.md#fetch-public-list-prices).

```python
from pathlib import Path

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

fixtures = Path("packages/core/tests/fixtures")
stack = parse_stack(fixtures / "stacks/terraform/aws_realistic", ParseOptions())
load = compile_definitions((fixtures / "definitions/aws_realistic.yaml").read_text())
prices = SnapshotPriceSource.load([Path("aws.jsonl.gz")])

evaluator = Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin())
result = evaluator.evaluate(stack, Scenario(name="now"), load, with_sweep=False)

print(round(result.estimate.totals.total_usd, 2), "USD per month")
for item in result.estimate.line_items:
    if not item.priced:
        print(item.address, item.component_id, item.reason)
first = result.load.bottlenecks[0]
print(first.address, first.dimension, f"{first.util_peak:.1%}")
```

```text
2637.27 USD per month
aws_instance.api[0] cpu_ms_per_s 29.5%
```

Pass `None` in place of `load` to price the stack without a load, as `stackweight estimate` does.
`usage={"aws_s3_bucket.media": {"stored_bytes": 536870912000}}` gives usage figures by hand.

## Parsing a stack

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

stack = parse_stack(Path("shop"), ParseOptions(var_overrides={"AWS::Region": "eu-west-1"}))
print(stack.stack_kind, len(stack.resources), len(stack.unknowns))
```

`parse_stack(root, options)` finds every root of every format under the directory `root`, parses each
one and merges them into one [`ParsedStack`](parsed-stack.md), as `stackweight parse` does. It raises
`StackNotFound` (`stackweight.parsers.errors`) when there is no infrastructure code. Variable files
outside `root` are refused unless `allow_external_var_files=True`. For a zip, use
[`extract_archive`](#safe-ingestion) first. The parsers below read one format each.

`stack.to_canonical_json()` returns the stack as sorted JSON, and
`ParsedStack.model_validate_json(data)` (`stackweight.models.parsed_stack`) reads it again.

## Parsing a Terraform stack

```python
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
```

### `ParseOptions`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `var_files` | `list[Path]` | `[]` | Extra `.tfvars` or `.tfvars.json` files, or parameter files for templates (`.json`, `.yaml`, `.bicepparam`), applied in order after the files found by name |
| `var_overrides` | `dict[str, JSONValue]` | `{}` | Variable and template parameter values that win over every file. `AWS::Region`, `AWS::AccountId` and, for Azure templates, `location` may be among them |
| `workspace` | `str` | `"default"` | Value of `terraform.workspace` |
| `extra_vars` | `dict[str, JSONValue]` | `{}` | Ansible extra vars; they win over every other Ansible variable |
| `clusters` | `dict[str, ClusterChoice]` | `{}` | What Kubernetes objects run on, by the directory they are in; `""` is for every directory without its own. See [Kubernetes](#kubernetes) |

Unknown fields are rejected.

### `TerraformParser().parse(root, options) -> ParsedStack`

- **Input:** `root` is the root module directory. Nothing outside it is read; `file()`,
  `templatefile()` and local module paths that leave it become unknowns.
- **Output:** a [`ParsedStack`](parsed-stack.md).
- **Errors:** the parser does not raise for problems inside the stack. Syntax errors,
  unreadable files, module cycles and reference cycles become `warnings`; values it cannot
  evaluate become `unknowns`.

## Parsing an Ansible stack

```python
from stackweight.parsers.ansible.parser import AnsibleParser
```

`AnsibleParser().parse(root, options)` takes the directory with the playbooks. `extra_vars` in the
options are the extra vars; the other fields have no meaning here. Problems inside the stack become
`warnings` and `unknowns`, as for Terraform. See [Parse an Ansible
stack](../getting-started/ansible.md).

## Parsing CloudFormation, SAM and CDK

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.cloudformation.cdk import CdkParser
from stackweight.parsers.cloudformation.parser import CloudFormationParser

stack = CloudFormationParser().parse(
    Path("shop/web.yaml"), ParseOptions(var_overrides={"AWS::Region": "eu-west-1"})
)
app = CdkParser().parse(Path("my-cdk-app"), ParseOptions())
```

- `CloudFormationParser().parse(root, options)` takes one template file, with the templates it
  nests found from there. SAM templates are expanded. For a directory of templates, use
  `parse_stack`.
- `CdkParser().parse(root, options)` takes the app's folder or its `cdk.out`. It never runs the
  app.
- Both return a [`ParsedStack`](parsed-stack.md), never read a file outside that folder,
  and do not raise for problems inside the stack. A broken file is a warning with its name and
  line, and a value they cannot know is an unknown.
- `parse_stack` adds `cloudformation.` or `cdk.` to every address, so that formats in one stack
  never collide. Addresses from these two parsers have no such prefix.

## Parsing Azure templates

```python
from stackweight.parsers.azure.parser import ArmParser, BicepParser
```

### `ArmParser().parse(root, options)`, `BicepParser().parse(root, options) -> ParsedStack`

- **Input:** `root` is one template file (`azuredeploy.json`, `main.bicep`). Modules, linked
  templates and loaded files are read from its directory and below.
- **Options:** `var_files` and `var_overrides` give parameter values; `location` in
  `var_overrides` also sets where the resource group is. `workspace` and `extra_vars` have no
  meaning here.
- **Output:** a [`ParsedStack`](parsed-stack.md). Addresses have no `arm.` or `bicep.` in front;
  `parse_stack` adds it.
- **Errors:** the parser does not raise for problems inside a template. Broken files and missing
  modules become `warnings`; values it cannot work out become `unknowns`.

`ArmParser(clock=...)` and `BicepParser(clock=...)` take a function that returns the time
`utcNow()` gives.

## Kubernetes

```python
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.parsers.registry import parse_stack
```

`parse_stack(root, options)` reads every format in a directory, manifests, Kustomize overlays and
Helm charts included, into one [`ParsedStack`](parsed-stack.md). `var_files` with a `.yaml` or
`.yml` name are Helm values files, and `var_overrides` are Helm values too
(`{"image.tag": "1.2"}`).

`ClusterChoice` says what the objects run on when the stack does not: `service` (`eks`, `aks`,
`gke` or `self-managed`), `cloud` (`aws`, `azure`, `gcp` or `own`), `region`, `node_type`,
`nodes`, `min_nodes`, `max_nodes`, or `cluster` for the address of one of several. For a
self-managed cluster there are `control_planes`, and for hardware of your own `node_cpu`,
`node_memory_gib` and `node_monthly_usd`. A service on another provider's cloud is refused with a
`ValidationError`. Every field may be left out; what is missing becomes an unknown to fill in on the resource
`kubernetes.kubernetes_cluster.cluster`.

`Estimate.clusters` is a list of `ClusterFit`, one per cluster that runs something:

| Field | Meaning |
|---|---|
| `address` | The cluster |
| `service` | Who runs it: `eks`, `aks`, `gke` or `self-managed` |
| `cloud` | The cloud its nodes are on: `aws`, `azure`, `gcp`, or `own` for hardware of your own |
| `pools` | Per node pool: `address`, `machine`, `nodes` (the average over the day) with `nodes_lowest` and `nodes_highest`, `limit`, `sized_by_pods`, what one node leaves for pods (`node_cpu`, `node_memory_gib`, `node_pods`), `cpu_share` and `memory_share` asked for, `monthly_usd` and `reason` |
| `workloads` | Per workload: `address`, `pods` that run, the `cpu` and `memory_gib` they ask for, `runs_on`, `monthly_usd` and `note`. The amounts are shares of the pools' cost, not on top of it |
| `unused_usd` | What the nodes cost that no workload asks for |
| `waiting` | Pods without a node in the busiest hour, with the reason |
| `notes` | What is assumed about the cluster |

## Safe ingestion

```python
from stackweight.ingest.archive import ArchiveLimits, ArchiveRejected, extract_archive
from stackweight.ingest.inventory import detect_stack
```

- `extract_archive(archive, dest, limits=ArchiveLimits())` extracts a zip into an empty
  `dest` and returns an `ExtractionResult` (`root`, `written`, `skipped`, `files_total`).
  It raises `ArchiveRejected` with `.reason` in `path_traversal`, `too_many_entries`,
  `too_large`, `ratio`, `encrypted` or `not_a_zip`, and leaves nothing behind.
- `ArchiveLimits` defaults: 20,000 entries, 1 GiB extracted, compression ratio 200.
- `detect_stack(root)` returns a `StackInventory` with `kind` (the one format found, such as
  `terraform` or `kubernetes`, or `mixed` or `empty`), `roots` (the roots of each format),
  `terraform_roots`, `ansible_roots` and `files_total`. An overlay, a chart and a set of
  manifests are each a root.

## YAML

```python
from stackweight.yamlsafe import load_yaml, load_yaml_all, YamlLoadError, YamlLimitExceeded
```

`load_yaml(text)` parses one document with alias, alias-expansion, depth and size limits.
Ansible Vault values load as `VaultValue` (an `Unknown`). Errors derive from `YamlLoadError`.

## Expressions

```python
from stackweight.expr import compile_expression, ExpressionError, ExprLimits
```

`compile_expression(source)` returns an `Expression` with `.references` (the dotted paths it
reads) and `.evaluate(activation)`, which returns a JSON value or an `Unknown` when any
referenced input is unknown. Errors raise `ExpressionError` with `.source` and `.message`.

## Catalog and resource graph

```python
from stackweight.catalog import Catalog
from stackweight.catalog.defaults import apply_defaults
from stackweight.catalog.expansions import apply_expansions, expansion_rule_for
from stackweight.graph import build_graph, group_tree, security_group_hulls
```

`Catalog.load_builtin()` loads the shipped catalog and `Catalog.load_dir(path)` another one;
`catalog.validate()` lists every problem (see [catalog format](catalog.md)).

`build_graph(stack, catalog)` returns a `StackGraph` with `resources` (by address) and
`edges`. It fills provider defaults, adds the catalog's edges, works out zones through
placement edges (an instance takes its subnet's zone) and adds derived resources such as a
database standby. `graph.zone_of(address)`, `graph.zones_of(address)`,
`graph.region_of(address)` and `graph.neighbours(address, kind)` answer lookups.

`group_tree(graph)` returns the diagram's containment groups (provider, region, network,
zone, subnet) as `GroupNode` trees; every resource is a member of exactly one group.
`security_group_hulls(graph)` maps each security group to its members.

## Units

```python
from stackweight.units import HOURS_PER_MONTH, parse_size, parse_ms, per_second, format_bytes
```

`HOURS_PER_MONTH` is 730. `parse_size("2KiB") == 2048`, `parse_size("2KB") == 2000`.

## Price fetchers and snapshot files

```python
from stackweight.pricing.fetchers import (
    AwsBulkFetcher,
    AzureRetailFetcher,
    GcpCatalogFetcher,
    PriceRow,
    build_client,
)
from stackweight.pricing.snapshot_file import read_snapshot, write_snapshot, SnapshotHeader
from stackweight.pricing.errors import FetchError, SnapshotCorrupt
```

- `build_client()` returns an `httpx.Client` that sends `User-Agent: stackweight/<version>`,
  has connect and read timeouts, does not follow redirects and refuses plain HTTP.
- `AwsBulkFetcher(client)`, `AzureRetailFetcher(client, rate_limit_per_s=5)` and
  `GcpCatalogFetcher(client, api_key)` each have `fetch(services, regions)`, which yields
  `PriceRow` values one at a time. `services` and `regions` are sets of names; `regions=None` means
  every region.
- `PageFetcher(provider, catalog.price_pages(provider), client)` does the same for the platforms whose
  prices are on pages, such as `cloudflare`. Its `problems` lists what could not be read.
- AWS offer files are streamed as CSV row by row, so memory stays flat however large the file
  is. Azure and GCP pages are read with a request rate limit, retries with backoff for
  5xx answers, long pauses and a slower rate after "too many requests" (429), and a 64 MiB cap per page.
- A failure raises `FetchError`; `.resume_from` holds where a later run can continue (an
  Azure page URL, `<service id>:<page token>` for GCP, `<service>/<region>` for AWS).
- `write_snapshot(rows, path, provider=..., source=...)` writes a gzip JSON Lines file whose
  first line is a `SnapshotHeader` (`format_version`, `provider`, `source`, `created_at`,
  `row_count`, `sha256_of_rows`). The file replaces `path` only once it is complete.
- `read_snapshot(path)` returns the header and a row iterator. The iterator checks every
  row, then the row count and the SHA-256 once the last row is read, and raises
  `SnapshotCorrupt` on any mismatch. Treat rows as provisional until it finishes.

To fetch one service and write it to a file:

```python
from pathlib import Path

from stackweight.pricing.fetchers import AwsBulkFetcher, build_client
from stackweight.pricing.snapshot_file import write_snapshot

with build_client() as client:
    rows = AwsBulkFetcher(client).fetch({"AWSQueueService"}, {"eu-west-1"})
    header = write_snapshot(rows, Path("sqs.jsonl.gz"), provider="aws", source="aws-bulk-api")
print(header.row_count)
```

`SnapshotPriceSource.load(paths)` (`stackweight.pricing.snapshot_source`) reads one file per provider
into the price source that the engines below take.

## Estimating cost

```python
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.adjustments import PricingAdjustments, Commitment, DisplayCurrency
from stackweight.estimate.model import Estimate, Flow, LineItem, ResourceState
```

`EstimateEngine(catalog, prices).estimate(graph, usage, adjustments, flows=(), excluded=frozenset())`
returns an `Estimate`. `usage` maps a resource address to monthly usage figures by usage key.

- Each line item has its quantity, unit, unit price, monthly cost in USD (`Decimal`), the
  price SKU and snapshot id, and the source of every input it read. An item without a price
  has `priced=False` and a `reason` that starts with a code: `no_cost_model`,
  `unknown_input`, `region_unknown`, `price_not_found`, `invalid_quantity`,
  `expression_failed`, `price_tiers`, `not_published` or `commitment_price_not_found`. See
  [What the reasons mean](../getting-started/estimate.md#what-the-reasons-mean).
- `totals` has `total_usd` and the sums `by_category`, `by_provider` and `by_service`.
- `resource_states` gives each managed resource one of `priced`, `priced_with_assumptions`
  (an assumed input was read), `free`, `excluded` or `unpriced`; `resource_reasons` says why
  for unpriced, excluded and derived resources.
- Hidden-cost rules add items with `category="hidden"` and `rule_id`.
- `PricingAdjustments` holds per-provider discounts, commitments, credits (`credits_usd`), the
  range multipliers (`range_low` 0.7, `range_high` 1.5), an optional display currency,
  `free_allowances` and `worked_out_usage` (both on by default) and `month_hours` (730 by default). Discounts,
  commitments, credits, free allowances and the discounts a provider applies by itself appear
  as their own negative line items (`adjustment:discount`, `adjustment:reserved`,
  `adjustment:savings_plan`, `adjustment:credit`, `adjustment:automatic_discount` and
  `adjustment:free_allowance`, the last three with a `label`).
- `alternatives` lists cheaper plans and settings with `monthly_usd`, `replaces_usd` and
  `saving_usd`. They are not part of any total.
- Line items on the same price are tiered on their summed quantity
  (`stackweight.estimate.account`); such items carry `tier_pool`. Where a free allowance
  replaces a free first tier of the price list, its line items show the price before the
  allowance.
- `range_usd` is the total with usage-driven items at the low and high multipliers. Items on
  worked-out figures count at the lowest and highest of those figures instead (`worked_out`).
  `display` holds the total and range in the display currency with the note
  `converted at <rate> on <date>`; USD figures are unchanged.
- `coverage.score` is `(priced + priced_with_assumptions + free) / (total - excluded)`. A priced
  resource with charges that have no price counts for the share of its charges that do, so a total
  that leaves something out never has a score of 1. `coverage.partly_priced` counts those resources
  and `coverage.charges_without_price` their charges. `coverage.left_out` lists what the code asks
  for that is no resource of the graph (a missing module, an unknown type): `what`, `count`,
  `reason`, `file` and `line`. Each counts as one resource without a price.

## Load engine

```python
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadEngine, LoadResult
from stackweight.benchmarks.source import LibraryBenchmarks, LayeredBenchmarks
```

`LoadEngine(catalog, benchmarks, prices).evaluate(graph, definitions, inputs, excluded,
with_saturation=True)` returns a `LoadResult` for a graph built with `build_graph`.

- `routing.demand` holds a `DemandFigure` per `(address, dimension)`: `per_s_avg`,
  `per_s_peak` (average times the peak factor; `storage_bytes` is growth per month and has
  no peak), `by_action` and a trace node. `routing.flows` are the data flows the estimate
  engine prices; `routing.unserved` lists demand whose target is switched off
  (`target_excluded`) or matches nothing (`no_match`); `routing.edges` are `data_flow`
  edges for the diagram. In JSON the pair keys are written `"<address>|<dimension>"`.
- Every relation for an operation receives the operation's full rate. Operations of an
  action that makes API requests start where those requests end (the instances behind the
  load balancer); other actions start outside the stack (`internet`).
- `utilisation` compares each demand figure with a capacity from the benchmark source:
  `util_avg`, `util_peak` and a band (`low` under 0.60, `mid` 0.60 to 0.90, `high` above
  0.90). When no entry applies, or a formula entry lacks an input, the band is
  `not_assessable` and `reason` says why. Utilisation too large to hold as a number is
  None with the `high` band.
  For a group that scales, `util_peak` is with the instances it has by then: `instances`. What the
  number it starts with would give is `util_at_start`. Both are None when scaling adds none.
- `bottlenecks` ranks the assessable pairs, the one that is full first on top. That goes by
  `util_peak`, and for a group that scales by the share of all it may have. `saturation_scale`
  is the driver scale at which a pair reaches 1.0 with every instance its scaling may add:
  worked out from `util_peak` when its demand grows linearly with the scale
  (`saturation_method="linear"`), otherwise found by bisection.
- `division` holds operations per second per action and resource (each hop counts);
  `usage` holds monthly usage per address from the catalog's usage mappings, plus
  `bytes_processed_per_month` on resources that flows pass through as a `via`.
- `time_of_day` is filled when `inputs.time_profile` holds 24 hourly multipliers that
  average 1.0.
- `latency` holds each action's response time at average and peak load, and `limits` every known
  limit with the multiple of the load it holds until (see [the load model](load-model.md)).
- `requests` holds each action that has a `request`, with its steps, time, bytes and cost, and
  `platforms` what moves from one platform to another.
- `diagnostics` lists problems in the definitions, with a `level`, a `path` and a `message`.
- `trace` holds every derivation node by id, down to driver values and benchmark entries.

`LoadInputs` changes the load without editing the definitions: `driver_values`, `peak_factor`,
`scale`, `time_profile`, `viewers`, `month` (of the stack's life, for stored data) and
`load_profile`.

`LibraryBenchmarks.load_builtin()` loads the shipped library (see the
[benchmark sources page](../benchmarks/SOURCES.md)); `LayeredBenchmarks(project_entries,
base)` puts a project's own entries over it, and `benchmarks_in(directory)` reads a folder of your own,
as `--benchmarks` does.

## Scenarios and evaluation

```python
from stackweight.scenario.model import Scenario
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.evaluator import Evaluator, Evaluation, evaluation_json, input_hash
from stackweight.scenario.files import load_scenario
from stackweight.scenario.compare import compare
```

A `Scenario` holds attribute `overrides`, `toggles`, `added_resources` (addresses get the
`added.` prefix), `attribute_fills`, `variable_fills`, `usage`, `load_inputs` and `pricing`. A
`count` fill on a placeholder such as `aws_instance.api[*]` creates `[0]` to `[n-1]`; a
`count` override on a group's base address resizes it; `placement.region` and
`placement.zone` move a resource. Every value a scenario sets has the source `override`.
`apply_scenario(stack, scenario, catalog)` returns the graph and the excluded addresses and
raises `ScenarioError` when an address matches nothing.

`Evaluator(catalog, prices, benchmarks).evaluate(stack, scenario, definitions, with_sweep=True,
with_saturation=True, usage=None)` applies the scenario, runs the load engine when
`definitions` is given, estimates the cost with the load's usage and flows (a figure in
`usage`, entered by hand, replaces the load's figure for the same address and key, at
every sweep scale), fills the division matrix's
monthly cost, and computes the sweep (20 driver scales from 0.1 to 5, each with its total
cost and peak utilisation). With a load profile in the scenario or the definitions it also
simulates the load over time; `with_timeline=False` leaves that out. The `Evaluation` holds
`estimate`, `load`, `sweep`, `timeline`, `access` (whether the stack's own rules allow each step),
`input_hash` (SHA-256 of the stack, scenario, definitions text and price snapshot ids, and
the hand-entered usage when there is some) and `duration_ms`. `evaluation_json(evaluation)`
is its canonical JSON without `duration_ms`. `load_scenario(text)` reads a scenario from
YAML or JSON, as `stackweight evaluate --scenario` does.

### Load over time

```python
from stackweight.load.drivers import LoadInputs
from stackweight.timeline.profiles import parse_profile, points_from_csv
from stackweight.timeline.schema import LoadProfileDef

profile = parse_profile("spike:to=5,rise=2m,hold=40m")
scenario = Scenario(name="rush", load_inputs=LoadInputs(load_profile=profile))
timeline = evaluator.evaluate(stack, scenario, definitions, with_sweep=False).timeline
print(timeline.summary.first_problem, timeline.survival)
```

`LoadProfileDef` takes the fields of [`load_profile`](../definitions.md#load-profile);
`points_from_csv(text)` reads points from a CSV. Both raise `ProfileError` with a plain message.
The fields of `timeline` are listed under [the result](load-model.md#the-result).

`compare(base, other)` returns the total cost delta, per-resource cost and peak utilisation
deltas, and the line items that changed, appeared or went away.

## Who can reach what

```python
from pathlib import Path

from stackweight.access import access_map
from stackweight.catalog import Catalog
from stackweight.graph import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

stack = parse_stack(
    Path("packages/core/tests/fixtures/stacks/terraform/outside_app"), ParseOptions()
)
found, _ = access_map(build_graph(stack, Catalog.load_builtin()))
for reach in found.reach:
    print(reach.address, reach.level)
for finding in found.findings:
    print(finding.severity, finding.message)
```

`access_map(graph, paths=())` returns an `AccessMap` and a list of `PathCheck`, as `stackweight access`
shows it. `reach` says who can reach each resource: `internet`, `cloudflare`, `cloudfront`,
`addresses`, `network`, `closed` or `unknown`. `permissions` says what each role may do. `findings` are
warnings and notes. `paths` are pairs of addresses, and for each one the `PathCheck` says whether the
network and the roles allow it.

## Several deployments, and what changed

```python
from pathlib import Path

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.history.copies import evaluate_copies
from stackweight.history.explain import Version, explain
from stackweight.history.flow import flow
from stackweight.history.markdown import change_markdown
from stackweight.history.system import SystemSettings, arrange
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

prices = SnapshotPriceSource.load([Path("aws.jsonl.gz"), Path("azure.jsonl.gz")])
evaluator = Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin())
settings = SystemSettings(roles={"staging": "copy"})
load = compile_definitions(Path("shop/load.yaml").read_text())
now = Scenario(name="now")

before, after = (
    arrange(parse_stack(Path(folder), ParseOptions()), settings) for folder in ("shop", "after")
)
change = explain(Version(before, load, now, evaluator), Version(after, load, now, evaluator))
print(change.delta_usd, change.summary)
print(change_markdown(change))

evaluation = evaluator.evaluate(after, now, load, with_sweep=False)
for copy in evaluate_copies(evaluator, after, now, load):
    print(copy.name, copy.evaluation.estimate.totals.total_usd)
for hop in flow(evaluation, "share_photo", stack=after, definitions=load).hops:
    print("  " * hop.level, hop.label, hop.per_s, hop.usd)
```

A folder with several roots is read as one system. `stack.deployments`, `stack.links` and
`stack.overlaps` say what was found; `arrange(stack, settings)` applies roles, an order, owners and
clusters without reading the files again, and `assemble(parts, settings, clock)` puts deployments
together that were read one by one. Give the evaluator the whole stack: it counts the live system
only, and what two deployments declare once.

`explain(before, after, same_inputs=False)` returns a [`Change`](comparison.md). The steps add up to
the difference exactly. They can have more digits than Python's default decimal context keeps, so add
them under `decimal.localcontext(prec=400)`. `flow(evaluation, action, scale=1.0)` returns a
[`Flow`](comparison.md#request-flow) and raises `ValueError` when there is no load or no such action.

