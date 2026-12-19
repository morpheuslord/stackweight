# Python API reference

The stable entry points in the current version. Everything else under `stackweight` may
change between alpha releases.

## Parsing a Terraform stack

```python
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
```

### `ParseOptions`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `var_files` | `list[Path]` | `[]` | Extra `.tfvars` or `.tfvars.json` files, applied in order after the auto files |
| `var_overrides` | `dict[str, JSONValue]` | `{}` | Variable values that win over every file |
| `workspace` | `str` | `"default"` | Value of `terraform.workspace` |
| `extra_vars` | `dict[str, JSONValue]` | `{}` | Ansible extra vars; they win over every other Ansible variable |

Unknown fields are rejected.

### `TerraformParser().parse(root, options) -> ParsedStack`

- **Input:** `root` is the root module directory. Nothing outside it is read; `file()`,
  `templatefile()` and local module paths that leave it become unknowns.
- **Output:** a [`ParsedStack`](parsed-stack.md).
- **Errors:** the parser does not raise for problems inside the stack. Syntax errors,
  unreadable files, module cycles and reference cycles become `warnings`; values it cannot
  evaluate become `unknowns`.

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
- `detect_stack(root)` returns a `StackInventory` with `kind` (`terraform`, `ansible`,
  `mixed` or `empty`), `terraform_roots`, `ansible_roots` and `files_total`.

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
  `PriceRow` values one at a time. `regions=None` means every region.
- AWS offer files are streamed as CSV row by row, so memory stays flat however large the file
  is. Azure and GCP pages are read with a request rate limit, retries with backoff for 429
  and 5xx answers, and a 64 MiB cap per page.
- A failure raises `FetchError`; `.resume_from` holds where a later run can continue (an
  Azure page URL, `<service id>:<page token>` for GCP, `<service>/<region>` for AWS).
- `write_snapshot(rows, path, provider=..., source=...)` writes a gzip JSON Lines file whose
  first line is a `SnapshotHeader` (`format_version`, `provider`, `source`, `created_at`,
  `row_count`, `sha256_of_rows`). The file replaces `path` only once it is complete.
- `read_snapshot(path)` returns the header and a row iterator. The iterator checks every
  row, then the row count and the SHA-256 once the last row is read, and raises
  `SnapshotCorrupt` on any mismatch. Treat rows as provisional until it finishes.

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
  `expression_failed`, `price_tiers` or `commitment_price_not_found`.
- `resource_states` gives each managed resource one of `priced`, `priced_with_assumptions`
  (an assumed input was read), `free`, `excluded` or `unpriced`; `resource_reasons` says why
  for unpriced, excluded and derived resources.
- Hidden-cost rules add items with `category="hidden"` and `rule_id`.
- `PricingAdjustments` holds per-provider discounts, commitments, the range multipliers
  (`range_low` 0.7, `range_high` 1.5) and an optional display currency. Discounts and
  commitments appear as their own negative line items (`adjustment:discount`,
  `adjustment:reserved`, `adjustment:savings_plan`); no other item changes.
- `range_usd` is the total with usage-driven items at the low and high multipliers.
  `display` holds the total and range in the display currency with the note
  `converted at <rate> on <date>`; USD figures are unchanged.
- `coverage.score` is `(priced + priced_with_assumptions + free) / (total - excluded)`.
