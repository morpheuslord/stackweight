# Catalog format

The catalog tells Stackweight how to price each resource type, which values a provider uses
when the code leaves them unset, which resources a configuration implies, and which charges
hide behind configuration and topology. It is data, not code: YAML files shipped inside the
`stackweight` package under `stackweight/catalog/data/`. Adding a type or a rule needs no
code change.

You need this page to use figures of your own in place of an assumption, to price a type that is
missing, or to follow why a line item costs what it does. What is covered today is on the
[catalog coverage](../catalog/coverage.md) page. To send a change to the project, follow
[Contributing to the catalog](../catalog/CONTRIBUTING-CATALOG.md) as well.

## Use a catalog of your own

`estimate`, `evaluate`, `load` and `compare` take `--catalog DIRECTORY`. Start from a copy of the
shipped files:

```sh
cp -r packages/core/src/stackweight/catalog/data my-catalog
```

Without the repository, this prints where the installed package keeps them:

```sh
python -c "from stackweight.catalog.loader import BUILTIN_DIR; print(BUILTIN_DIR)"
```

This example has one server that does not say how large its root volume is. Save it as
`tiny/main.tf`:

```hcl
provider "aws" {
  region = "ap-south-1"
}

resource "aws_instance" "web" {
  ami           = "ami-0123456789abcdef0"
  instance_type = "m6i.large"
}
```

The catalog assumes 8 GiB. If your images have 20, change that rule in
`my-catalog/aws/defaults/compute.yaml`:

```yaml
- type: aws_instance
  attribute: root_block_device.volume_size
  value: 20
  source: assumed
  reason: our own images have a root volume of 20 GiB
  reference: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/RootDeviceStorage.html
```

Check the directory, then use it. The prices are made up:

```console
$ stackweight catalog validate --dir my-catalog
catalog is valid: 536 cost models, 3301 free types, 32 hidden-cost rules
$ stackweight prices import \
    packages/core/tests/fixtures/pricing/snapshots/aws_realistic.rows.jsonl \
    --out prices.jsonl.gz --source "fixture: made-up prices"
wrote prices.jsonl.gz: 45 aws price rows
$ stackweight estimate tiny --prices prices.jsonl.gz --catalog my-catalog
RESOURCE          COMPONENT            CATEGORY     QUANTITY  MONTHLY USD
aws_instance.web  instance_hours       fixed        730 hour        73.00
aws_instance.web  root_volume_storage  hidden    20 GB-month         1.82

Total: 74.82 USD per month
...
```

With the shipped catalog the volume has 8 GB and the total is 73.73 USD.

A mistake is reported with its file and entry, and the exit code is 1. No estimate is made with
such a directory. Here `source` was written as `sauce`:

```text
aws/defaults/compute.yaml: entry 5: sauce: Extra inputs are not permitted
aws/defaults/compute.yaml: entry 5: source: Field required
2 problem(s) found
```

The option replaces the whole catalog, so keep the files you do not change. The
[mapping files](#mapping-files) and the [assumed values of data
sources](#free-types-edges-and-data-source-assumptions) are used while a stack is parsed and always
come from the package. `stackweight catalog coverage --dir my-catalog` lists what your copy covers.

## Layout

```text
manual_usage_keys.yaml        usage figures entered by hand
<provider>/                   aws, azure, gcp or another platform, see below
    costmodels/<type>.yaml    one cost model per file, named after its type
    defaults/*.yaml           provider defaults
    expansions/*.yaml         derived resources
    hidden/*.yaml             hidden-cost rules
    free.yaml                 types with no charge of their own
    edges.yaml                network relationships declared through attributes
    usage_map.yaml            load dimensions turned into usage figures
    usage_assumptions.yaml    usage figures worked out from the stack when nobody gave them (optional)
    links.yaml                attributes a resource takes from another one (optional)
    tables.yaml               lookup tables shared by the provider's rules (optional)
    assumptions.yaml          assumed values for data sources (optional)
    free_allowances.yaml      always-free monthly allowances (optional)
    automatic_discounts.yaml  discounts the provider applies by itself (optional)
    commitments.yaml          names of committed rates in the price list (optional)
    plans.yaml                flat-rate plans offered as an alternative (optional)
    swaps.yaml                settings that cost less for the same work (optional)
    accounts.yaml             fees and credits of an account's plan (optional)
    prices.yaml               where a published page holds each price (optional)
cloudformation/*.yaml         CloudFormation types and properties, see Mapping files
arm/*.yaml                    Azure resource types and properties, see Mapping files
ansible/*.yaml                Ansible modules and arguments, one file for each collection
```

Types use Terraform resource type names for every provider (`aws_instance`,
`azurerm_linux_virtual_machine`, `google_compute_instance`). A type must sit in the folder of
its provider:

| Folder | Types that start with | Prices come from |
| --- | --- | --- |
| `aws` | `aws_` | A price list |
| `azure` | `azurerm_`, `azapi_` | A price list |
| `gcp` | `google_` | A price list |
| `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `twingate`, `tailscale` | The folder's name and `_` | [Published pages](#prices-from-a-page) |
| `rediscloud`, `snowflake`, `databricks` | The folder's name and `_` | Nowhere a program can read. You give them in the [load definitions](../definitions.md#services) |
| `kubernetes` | `kubernetes_`, `helm_`, `kubectl_` | The cluster's cloud, or what you say your own hardware costs |
| `outside` | `outside_` | The load definitions |

Every file says where its content comes from: cost models list provider pricing pages in
`references`, and every rule has a `reference`. A file that follows a cost model of another
open source project says so in its header comment and in its `derived_from_` field.

## Expressions

Quantities, conditions and price filter templates are CEL expressions (see
[ADR-0002](../adr/0002-expression-language.md)). Numbers read from resources reach CEL as
doubles. An expression that reads an unknown value returns that unknown with its reason
instead of a guess, and the line item shows the reason.

Read optional attributes with `has()`: `has(attrs.multi_az) && attrs.multi_az`. Reading a
missing key is an error. Nested blocks are lists, so their arguments are read through the
first block: `attrs.root_block_device[0].volume_size`.

Values are tidied before an expression sees them, because modules pass them on in many forms:

- An attribute set to `null` counts as not set.
- `"true"` and `"false"` written as text become booleans.
- A number written as text (`"100"`) is read as a number when the expression needs one.

Three functions cut names apart, next to CEL's own `contains`, `startsWith`, `endsWith` and
`matches`:

| Function | Result |
| --- | --- |
| `text.replace('a', 'b')` | The text with every `a` replaced |
| `text.part('.', 1)` | One piece of the text cut at the separator, counted from 0, or from the end with a negative number |
| `text.capture('rhel-?([0-9]+)')` | The first group of a regular expression, or empty text without a match |

`list.total()` adds up a list of numbers: `attrs.disks.map(d, d.size).total()`. An empty list
gives 0.

What an expression may read depends on where it is:

| Where | Names |
| --- | --- |
| Cost model component | `attrs`, `usage`, `tables`, `month_hours`, `priced_on`, `unit_bytes`, `region`, `zone`, `spec`, `subnet_count` |
| Cost model gap `when` | `attrs`, `tables`, `priced_on`, `region` |
| Hidden rule, `scope: resource` | `resource` (`type`, `attrs`, `zone`, `region`), `usage`, `tables`, `month_hours`, `priced_on`, `unit_bytes`, `spec` |
| Hidden rule, `scope: flow` | `flow` (`bytes_per_month`, `source_zone`, `target_zone`, `source_type`, `target_type`, `via_type`, `crosses_zone`, `leaves_provider`, `source_cloud`, `target_cloud`, `target_region`, `same_cloud`, `same_region`, `crosses_region`), `unit_bytes` |
| Default rule `when` | `attrs`, `region` |
| Expansion rule `when` | `attrs`, `region`, `zone` |
| Link rule `value` | `attrs` of the resource referred to |
| Swap `when` | `attrs`, `tables`, `priced_on` |

`month_hours` is the hours of the month: 730 unless the project or the adjustments file sets it.
Write every hourly quantity with it, never with 730. `priced_on` is the day of the price
snapshot as text (`2026-12-25`), so a charge that starts on a date is compared with it:
`tables.eks_extended_support[string(attrs.version)] <= priced_on`.

`subnet_count` is the number of subnets the resource is placed in. It is known even when their ids
are not, so a load balancer in two subnets has two addresses before it is deployed.

`spec` is the published size of the resource's machine type (`vcpu`, `memory_gib`), taken
from the price source. For AWS the size comes from the price rows. Azure and GCP price lists
carry no sizes, so the snapshot price source reads them from
`packages/core/src/stackweight/pricing/data/<provider>/instance_specs.yaml`, where each family
names the provider page its figures were copied from and the day it was read. A machine type
that no file lists leaves `spec` unknown, and so do the components that use it.

## Cost models

```yaml
type: aws_nat_gateway
provider: aws
references:
  - https://aws.amazon.com/vpc/pricing/
components:
  - id: hours
    unit: hour
    quantity: "month_hours"
    price:
      service: AmazonEC2
      filters: {productFamily: NAT Gateway, usagetype_suffix: NatGateway-Hours}
```

| Field | Meaning |
| --- | --- |
| `id` | Unique within the model |
| `unit` | The unit of the quantity as shown to users |
| `unit_bytes` | Bytes in one unit, for byte quantities; readable as `unit_bytes` |
| `quantity` | CEL giving the monthly quantity |
| `usage_keys` | Usage figures the quantity reads. A component with any is a usage cost, otherwise a fixed cost |
| `optional_usage_keys` | Usage figures the expressions may read with `has()`; a missing one does not leave the component unpriced |
| `skip_without_usage` | Leave the component out when one of its `usage_keys` has no figure. For a charge that no setting in the code causes; the default shows the missing figure. When nothing else shows for the resource, the figure is asked for after all |
| `when` | CEL; the component is skipped when it is false |
| `without_allowance` | CEL; where it is true, no free allowance covers the component |
| `bundle` | For a price that covers several units of an account, such as Google Cloud's first five forwarding rules: `charged`, `covers` and the `beyond` filters of each unit after them |
| `price` | How to find the unit price, see below |
| `filters_checked` | The day the filters were checked against a live price list |

### Shapes without a price

`gaps` name a shape of the type that has no public price, and say what the person can do. A gap
whose `when` is true shows as an unpriced line with that text, so nothing is left out silently:

```yaml
gaps:
  - id: price
    when: "true"
    reason: >-
      Looker is sold on a contract; add your monthly fee under services in the load
      definitions
```

### Resources that cost nothing by themselves

`no_charge` says why a resource is free while none of its components and gaps applies to it. The
estimate then lists it as free, with this reason:

```yaml
no_charge: the first ten tunnels are included in the price of the gateway
```

A test prices each type with no setting and no usage figure, and fails when one shows neither a
line nor such a reason.

### Lookup tables

`tables` in a cost model (or hidden rule) map a value of the code to the name the price list uses
for it, or to a published size. Read them as `tables.<name>[key]`, and test for a key with
`in`. Tables that several files need live in the provider's `tables.yaml`, with the
`references` they were written from. The dates on which extended support starts are kept there.

### Price selectors

A catalog file never holds a price. `price` is a selector into a price snapshot:

| Field | Meaning |
| --- | --- |
| `service` | The provider's service: an AWS service code (`AmazonEC2`), an Azure `serviceName` (`Virtual Machines`) or a Google Cloud service name (`Compute Engine`) |
| `filters` | Price attributes that must match |
| `unit` | The provider's unit the price must be in; any when unset |
| `term` | `on_demand` (default), `reserved` or `savings_plan` |
| `tie_break` | Attribute names used in order when several prices match; the lowest value wins |
| `region` | Where the provider files the price when it belongs to no region: `global`, `aws-other` (AWS prices outside its regions, such as hosted zones), `Global` or `Zone 1` (Azure). It may hold a template, as a filter does, for a place that the code gives: `"${attrs.location}"`, `"${tables.zones[attrs.peering_location]}"`, or `"${attrs.destination_region}"` for a copy in another region |

Without `region`, the region comes from the resource. A price from another region is never used.

### Filters

A filter key names a price attribute and must match its value exactly. When no attribute
has that exact name, a key ending in an operator matches part of the attribute named by the
rest of the key:

| Key ending | Matches when the attribute |
| --- | --- |
| `_prefix` | starts with the value |
| `_suffix` | ends with the value (AWS usage types carry a region prefix such as `EU-`) |
| `_isuffix` | ends with the value, ignoring letter case (`-kafka.m5.large` matches `APS3-Kafka.m5.large`) |
| `_name` | is the value once the region code is taken off: `Endpoint-Hour` matches `EU-Endpoint-Hour`, not `EU-Secondary-Endpoint-Hour`. The safest choice for an AWS usage type |
| `_contains` | holds the value |
| `_not_contains` | is there and does not hold the value, used to leave out variants such as spot prices; `Windows\|Cloud` leaves out both |

A `*` at the start or the end of a value stands for any text there: `*-NatGateway-Hours`. Anywhere
else it is an error.

When the filters still match several prices, the `tie_break` attributes decide first; then a
standard AWS row is preferred to a variant whose usage type names extended support, a
regional NAT gateway or annotation requests; then the lowest price above zero wins, so a free
row never hides a paid one. A meter that a price list holds twice under two names is read once.
Do not count on the last rule: write filters that match one price.

A value may hold `${...}` templates, which are CEL filled from the component's names:
`instanceType: "${attrs.instance_type}"`. A template must give text or a whole number.

Attribute names per provider:

| Provider | Attributes |
| --- | --- |
| AWS | The attributes of the Price List API offer files: `productFamily`, `usagetype`, `instanceType`, `operatingSystem`, `tenancy`, `volumeApiName`, `databaseEngine`, `deploymentOption`, `group` and so on |
| Azure | The fields of the Retail Prices API: `productName`, `skuName`, `meterName`, `armSkuName` |
| Google Cloud | The SKU fields of the Cloud Billing Catalog API: `description`, `resourceFamily`, `resourceGroup` and `usageType` (from `category`) |

A filter that matches nothing leaves the component unpriced with reason `price_not_found`;
it never produces a wrong price. Filters without `filters_checked` are listed on the
coverage page for checking against a live price snapshot.

### Avoiding double counts

Each charge is priced in one place:

- a charge that belongs to a declared resource is in that resource's cost model;
- a charge the code implies without declaring it (a root volume, an implicit public address,
  log ingestion from a function) is a hidden-cost rule on the resource that implies it;
- a charge per byte moved between resources is a `flow` hidden-cost rule.

So the NAT gateway cost model prices hours and `aws.nat_data_processing` prices the bytes,
and log groups price stored logs while `aws.cloudwatch_logs` prices ingestion where the logs
come from.

## Usage

A usage key is a monthly figure the quantity needs, such as `stored_bytes` or
`requests_per_month`. Each key a type reads has a usage mapping for that type or an entry in
`manual_usage_keys.yaml`, whose description is shown next to the input field.

A usage mapping turns a load demand dimension into the figure:

```yaml
- type: aws_sqs_queue
  dimension: queue_message_per_s
  usage_key: requests_per_month
  factor: SECONDS_PER_MONTH
```

`factor` is a number, or `SECONDS_PER_MONTH` or `HOURS_PER_MONTH`. The dimension is a load
engine figure for the resource, at average load:

- a demand dimension, such as `object_put_per_s`, `api_request_per_s` or `network_bps`
  (bytes per second, including bytes that pass through the resource as a `via`);
- `<operation>_per_s` for an operation the resource handles, such as `bytes_out_per_s`
  (bytes per second for byte operations);
- `storage_bytes`, which is already growth per month (use `factor: 1`).

The figures of Kubernetes workloads (`cpu_ms_per_s`, `memory_mb`, `requests_per_s` and
`messages_per_s`) are per second, not per month, and no cost component reads them: they decide how
many pods the autoscaler starts, and so how many nodes are priced.

A mapping whose dimension the load engine does not produce, such as `queries_per_s`, leaves
the usage key to manual input. A resource that data passes through as a `via` (a NAT
gateway) also gets `bytes_processed_per_month` from those flows, unless a mapping already
fills that key.

### Figures nobody gave

Some charges depend on a figure that no load brings and people seldom know: how many changes AWS
Config records, how many bytes a flow log writes. `usage_assumptions.yaml` says how to work them
out from the stack, so that the charge has a price with a range and a reason instead of a gap:

```yaml
- types: [aws_config_configuration_recorder]
  usage_key: configuration_items_per_month
  value: "stack.resources * 6.0"
  range: [0.3, 3]
  reason: "Assumed: each resource of the stack is recorded six times a month, for deployments and daily changes"
  reference: https://docs.aws.amazon.com/config/latest/developerguide/config-concepts.html
```

| Field | Meaning |
| --- | --- |
| `types` | The resource types it fills the figure for |
| `usage_key` | The figure; a charge of the type, or another rule, must read it |
| `value` | The monthly figure, an expression |
| `range` | The lowest and highest figure to expect, as multiples of the value |
| `when` | Optional condition; the rule applies when it is true |
| `reason` | Where the figure comes from, shown to people. Start it with "Assumed:" when a number in it is not the provider's |
| `reference` | The page that says what is counted |

Expressions read `attrs`, `region`, `month_hours`, `usage` (the figures of the same resource known
so far) and `stack`:

| Name | Value |
| --- | --- |
| `stack.resources` | Resources in the code of the same provider, instances counted |
| `stack.types['aws_s3_bucket']` | How many of them have that type, 0 when none |
| `stack.vcpus` | vCPUs of its virtual machines and node groups; two for a size with no published figure |
| `stack.machines` | Its virtual machines, instances of scale sets and groups counted; nodes of Kubernetes clusters are not |
| `stack.node_vcpus` | vCPUs of the nodes of its Kubernetes clusters |
| `stack.requests_per_month` | Requests the load brings; not there without a load, so test it with `has()` |
| `stack.bytes_out_per_month` | Bytes the load sends out of the stack; not there without a load |

- A figure from the load, the load definitions or the usage file always wins.
- Rules of a type are tried in the order of the file, and the first that gives a figure is used.
- Rules run again until nothing new is found, so one may use the figure of another. Its low and
  high end start from the other's low and high, so doubts add up. A rule that tests for a figure
  with `has(usage.…)` waits until no other rule can still give it.
- A rule that reads something the resource or the stack does not have gives nothing, and the
  figure is asked for as before. So does a value below 0 or one that is no number.
- What follows from the links between resources is worked out by Stackweight itself: logs go to
  their log group or bucket, and stay there for its retention.

A usage key with a rule needs no entry in `manual_usage_keys.yaml`, but one still helps: its
description is what people see when they enter their own figure.

## Provider defaults

```yaml
- type: aws_instance
  attribute: root_block_device.volume_size
  value: 8
  source: assumed
  reason: the root volume size comes from the AMI, which needs a live lookup; 8 GiB assumed
  reference: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/RootDeviceStorage.html
```

A default fills an attribute only when the code leaves it out. It never replaces a value
from code, a variable or an override, and an attribute that is present but unknown stays
unknown. `source: default` is a documented provider default; `source: assumed` is a value the
code cannot show and needs a `reason`. A dotted `attribute` names an argument inside the
first nested block; it also fills a block in which another argument is unknown. With `when`, the first rule for an attribute whose condition is true
applies; when the condition depends on an unknown value, the attribute becomes unknown with
that reason.

## Links

Some figures are set on another resource: the instance type of an autoscaling group is in its
launch template. `links.yaml` copies such a value along the reference:

```yaml
- type: aws_autoscaling_group
  attribute: instance_type
  via: [launch_template, mixed_instances_policy]
  target: aws_launch_template
  value: attrs.instance_type
```

`via` names the attributes whose reference is followed, tried in order, and `value` is CEL over
the target's attributes. A value the code sets on the resource itself is never replaced. When
the target sets a block with one unknown argument, the known ones are still copied.

With `reverse: true` the reference goes the other way: `via` names the attributes of the target
that point at this resource, as `aws_ecs_cluster_capacity_providers` points at its cluster.
`unless` lists attributes that switch the rule off when the code sets one of them.

## Expansion rules

```yaml
- id: aws.rds_multi_az_standby
  type: aws_db_instance
  when: "has(attrs.multi_az) && attrs.multi_az == true"
  derived_type: aws_db_instance
  name_suffix: standby
  placement: other_zone
  cost: parent
  reference: https://aws.amazon.com/rds/features/multi-az/
```

A rule adds a derived resource at `<parent>#<name_suffix>`, linked to its parent by a
`derived` edge, with the parent's attributes. `placement` is `same` (the parent's zone),
`other_zone` (a zone of the region other than the parent's) or `per_subnet_zone` (one node per
zone of the parent's subnets, at `<parent>#<name_suffix>["<zone>"]`). With `cost: parent` the
parent's cost model or a hidden-cost rule on the parent already prices the node, so the node
adds no cost of its own; with `cost: self` the node is priced by its own cost model. When the
condition cannot be decided, the node is added and marked conditional.

## Hidden-cost rules

```yaml
- id: aws.ebs_root_volumes
  title: EBS root volumes
  provider: aws
  scope: resource
  applies_to: [aws_instance]
  when: "true"
  components: [...]
  explanation: Every instance has an EBS root volume that is charged like any other volume.
  reference: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/RootDeviceStorage.html
```

`scope: resource` rules run for each resource of a type in `applies_to`. `scope: flow` rules
run for each data flow between resources; `applies_to` lists source types or `"*"`.
Components have the same fields as cost model components. `title` is an optional short name
(60 characters at most) used where hidden costs are listed, such as the project overview.
`explanation` is the plain text shown to users next to the line items.

The rule fires when `when` is true. A condition that reads an unknown value (a zone that is
not known) gives unpriced line items with the reason, so a possible charge is shown. An
optional `unless` is checked first: when it is true the rule does not fire at all, and when
it is unknown `when` decides. Use it for facts that rule the charge out, such as a flow that
ends at a service without zones:

```yaml
  unless: "flow.target_type in ['aws_s3_bucket', 'aws_sqs_queue']"
  when: "flow.crosses_zone && !flow.leaves_provider"
```

## Free types, edges and data source assumptions

`free.yaml` lists types that cost nothing by themselves, with the pages that say so. They
count as covered with state `free` and still appear on the diagram.

`edges.yaml` declares the relationships a type holds through an attribute:

```yaml
- type: aws_instance
  attribute: subnet_id
  kind: placement
  placement_from: availability_zone
```

Each reference through the attribute also becomes an edge of `kind` (`network`,
`placement` or `security_group`). With `placement_from`, a resource whose zone is unknown
takes the zone of the resources it references: their `placement_from` attribute, or their
own zone when they have no such attribute. Security group edges draw the hulls around
their members on the diagram.

`assumptions.yaml` gives assumed attribute values for data sources that would otherwise need
a live lookup. The parser reads them from the built-in catalog. Every value taken from here,
and every attribute computed from one, is marked `assumed` with the reason
`catalog assumption for <type>: <reason>`, so the coverage view lists it.

```yaml
- type: aws_availability_zones
  regions:
    us-east-2:
      names: [us-east-2a, us-east-2b, us-east-2c]
  skip_if_set: [all_availability_zones, exclude_names, exclude_zone_ids, filter]
  reason: zone names stated by AWS for the region
  reference: https://docs.aws.amazon.com/global-infrastructure/latest/regions/aws-availability-zones.html
- type: aws_region
  attributes:
    region: "{region}"
    name: "{region}"
  skip_if_set: [name, endpoint]
  reason: the region set in the provider configuration
  reference: https://github.com/hashicorp/terraform-provider-aws/blob/main/website/docs/d/region.html.markdown
```

| Field | Meaning |
| --- | --- |
| `type` | The data source type. |
| `attributes` | Values assumed in every region. |
| `regions` | Values for named regions, merged over `attributes`. When set, a data source in a region it does not list stays unknown. |
| `skip_if_set` | Arguments that change the result. When the configuration sets one, nothing is assumed. |
| `reason` | Shown with every use. |
| `reference` | The provider page the values come from. |

An entry needs `attributes` or `regions`. A string value may hold `{region}`, which becomes the
data source's region (its own `region` argument, else its provider configuration's region), and
the name of any argument the data source sets, such as `{family}`. Values set in the
configuration are kept.

When nothing can be assumed, the data source stays unknown and the reason says why:
`data source requires live lookup: <type> (no assumed values for region eu-west-1)`,
`(region not known)`, `(family not known)` or `(configuration sets exclude_names)`.

Only list values a provider page states. Zone names in particular differ by region and, in
some older AWS regions, by account, so a region goes into `regions` only when a provider
page lists its zone names in full; cite the page and the day you read it in the file's
header comment. Values that belong to the caller's account, such as `aws_caller_identity`,
`azurerm_client_config` or `google_client_config`, are never assumed.

The built-in catalog lists `aws_availability_zones` (us-east-2), `aws_region`,
`google_compute_zones` (africa-south1) and `google_compute_image` (by its family).

## Free allowances

`free_allowances.yaml` lists what a provider gives every account free each month. After
pricing, the estimate takes each allowance off once per scope, from the priced line items
it matches, and shows the saving as its own negative line on `adjustment.<provider>`
(component `adjustment:free_allowance`, rule id `<provider>.free.<id>`). The project setting
"Apply free allowances" (`free_allowances` in an adjustments file) turns this off.

```yaml
- id: cloudfront_data_out
  label: CloudFront 1 TB data out
  service: AmazonCloudFront
  filters:
    productFamily: Data Transfer
    transferType: CloudFront Outbound
  unit: GB
  amount: 1024
  scope: account
  source: https://aws.amazon.com/cloudfront/pricing/
  checked: 2026-12-23
```

| Field | Meaning |
| --- | --- |
| `id` | Unique within the provider. |
| `label` | What it covers, in plain words; the line reads `<Provider> free allowance: <label>`. |
| `service` | The price's service code. |
| `filters` | Conditions on the chosen price's attributes, written like price filters (`_suffix`, `_contains`, `*` and so on), without templates. |
| `unit` | The line item unit `amount` is in; only line items in that unit match. |
| `amount` | Units free each month. |
| `scope` | `account` (once for the stack), `region` (once per region) or `resource` (once per resource). |
| `per_hour` | `amount` is given in every hour (Cosmos DB's free 1,000 RU/s), so it follows the hours of the month. |
| `enabled_by` | A resource `type` and the `attributes` that turn the allowance on, for one an account has to choose. Without it everybody gets it. |
| `source` | The provider page that states it. |
| `checked` | The day the source was read. |

How the allowance meets the price tiers:

- Line items on the same price (provider, region, SKU and unit) are tiered together first,
  on their summed quantity, as providers bill them.
- The free units are the first of the month: the paid tiers count from where the allowance
  ends, as the Azure and Google Cloud price lists write it.
- When the price list already carries the allowance as a free first tier (Azure's first
  100 GB of egress, SNS's first million requests), that tier is taken out and the allowance
  applied in its place, so it is counted once, with the scope given here, and the line items
  show the price before the allowance.
- An allowance that matches several prices (internet egress from two regions) is shared
  across them in proportion to their quantity.

## Automatic discounts and committed rates

`automatic_discounts.yaml` lists discounts a provider applies by itself. Google Cloud's sustained
use discount charges each quarter of the month less than the one before:

```yaml
- id: sustained_use_n1
  label: sustained use discount on N1, M1 and M2 machines and their GPUs
  levels: [100, 80, 60, 40]
  prices:
    - {service: Compute Engine, filters: {description_prefix: "N1 Predefined Instance"}}
  source: https://docs.cloud.google.com/compute/docs/sustained-use-discounts
  checked: 2026-12-25
```

The discount is a line of its own (`adjustment:automatic_discount`). Hours a commitment covers get
none, and machines that a load profile starts for part of the day get what those hours earn.

`commitments.yaml` says under which name a price list files the committed rate of an on-demand
price, where the two are named apart: Google Cloud's machines, and the vCores of Azure databases.
`keep` lists the attributes both share. AWS keeps both under the same attributes, so it needs no
entry.

```yaml
- service: Azure Database for PostgreSQL
  price: {productName_prefix: "Azure Database for PostgreSQL Flexible Server", skuName: "1 vCore"}
  commitment: {skuName: vCore}
  keep: [productName]
```

## Plans and swaps

Both offer something cheaper next to the estimate; neither changes a total.

`plans.yaml` holds flat-rate plans that replace a resource's usage charges:

```yaml
- id: vercel.flat_rate_cdn.10m
  type: vercel_project
  title: Flat Rate CDN 10 million requests
  price: {service: Vercel, region: global, filters: {price: cdn_10m}}
  limits: {requests_per_month: 10000000, bytes_out_per_month: 50000000000000}
  replaces: [cdn_requests, fast_data_transfer]
  explanation: >-
    Ten million requests and 50 TB a month at a fixed price. A one-day spike is not billed.
  reference: https://vercel.com/docs/pricing/flat-rate-cdn
```

`limits` gives the most the plan includes of each usage key: a use above any of them does not fit.
`replaces` names the components whose charges it covers. A plan has a `price`, or `monthly_usd` when
the provider's price list leaves its plans out. That is the one amount a catalog file may hold.

`swaps.yaml` holds settings that do the same work for less:

```yaml
- id: aws.gp3_volume
  applies_to: [aws_ebs_volume]
  when: "attrs.type == 'gp2' && attrs.size <= 1000"
  set: {type: gp3}
  title: gp3 volume instead of gp2
  explanation: >-
    A gp3 volume costs a fifth less for each GB and gives 3,000 IOPS and 125 MB/s at any size,
    which is as much as a gp2 volume up to 1,000 GB. The type can be changed while in use.
  reference: https://aws.amazon.com/ebs/pricing/
```

The estimate prices the resource again with the attributes in `set` (`null` takes one out) and
offers the swap when it saves money. Add one only for a change that keeps what the resource
does.

## Fees and credits of a plan

`accounts.yaml` holds what a platform charges once for the account, whatever the number of
resources:

```yaml
- id: workers_paid
  kind: fee
  title: Workers Paid plan
  applies_to: [cloudflare_workers_script, cloudflare_workers_kv_namespace, cloudflare_d1_database, cloudflare_queue]
  price: {service: Workers, filters: {price: paid_plan}}
  explanation: >-
    One monthly fee for the account that covers Workers, KV, D1 and Queues with the usage
    each includes. A small app can stay on the Workers Free plan, which stops at daily
    limits instead of charging; the code does not say which plan is in use.
  reference: https://developers.cloudflare.com/workers/platform/pricing/
```

It applies when the stack has any of the types in `applies_to`. With `kind: credit`, `price` is an
amount that comes with the plan, and `covers` lists the prices it pays for, each with a `service` and
`filters`.

## Prices from a page

Some platforms have no price list, only a pricing page. `prices.yaml` says where on the page each
price stands. The amount is read each time prices are fetched and is never written here:

```yaml
- url: https://raw.githubusercontent.com/cloudflare/cloudflare-docs/production/src/content/docs/r2/pricing.mdx
  reference: https://developers.cloudflare.com/r2/pricing/
  service: R2
  prices:
    - {sku: storage, section: [R2 pricing], row: Storage, column: Standard storage, expect: / GB-month, unit: GB-month, billing_step: 1, attributes: {class: Standard}}
```

A cost component finds it by the `service` and a filter `price` with the `sku`. A page has these
fields:

| Field | Meaning |
| --- | --- |
| `url` | The page as Markdown, with `{region}` in it when there is one page for each region |
| `reference` | The page people read |
| `service` | The service the prices are filed under |
| `regions` | The codes that fill `{region}` |
| `base_region` | The region the prices are for, when the page has only one. A resource elsewhere is priced with it, marked as assumed |
| `prices` | The prices on the page |

and each price:

| Field | Meaning |
| --- | --- |
| `sku` | Its id, unique on the page |
| `section`, `row`, `column` | For a price in a table: the headings above it, the start of the row's first cell and the start of the column's header |
| `each_row`, `skip_rows` | In place of `row`: one price for each row, with the first cell kept under this attribute, and rows to leave out |
| `phrase` | For a price in a sentence: the sentence, with `{amount}` where the price stands. `…` stands for up to 250 characters without an amount: `Teams … {amount} per user` finds a plan's price by its name |
| `expect` | Text the cell must hold. When the page changes, the price is left out with a warning in place of a wrong one |
| `after` | In a cell with several amounts, take the first after this text |
| `unit`, `per` | The unit, and how many units the amount is for (1000000 for a price per million) |
| `billing_step` | Units the provider rounds usage up to |
| `attributes` | Further attributes for the filters |

`stackweight prices check-pages` reads every page and lists the prices it cannot find. A component
whose platform does not publish the rate has `price: not_published` in its filters, and shows as
unpriced.

## Mapping files

A format that names its types differently from Terraform has mapping files. They turn a source
type into a canonical type, so the cost models, defaults and benchmarks above serve every format.
CloudFormation, SAM and CDK stacks share the files in `cloudformation/`, and ARM and Bicep those
in `arm/`, one for each group of services. A file is read only when a stack of that format is
parsed. Ansible has files of a similar shape in `ansible/`, one for each collection, with `modules` in
place of `types` and argument names in place of property paths.

```yaml
format: cloudformation
provider: aws
docs: https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/AWS_EC2.html
types:
  AWS::EC2::Volume:
    docs: https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/aws-resource-ec2-volume.html
    type: aws_ebs_volume
    attributes:
      availability_zone: AvailabilityZone
      size: {from: Size, as: number}
      type: VolumeType
      iops: {from: Iops, as: number}
      tags: {tags: Tags}
    placement: {zone: [AvailabilityZone]}
free:
  - AWS::EC2::VPCCidrBlock
```

A file for Azure, where every resource has a name, tags and a location, says that once:

```yaml
format: arm
provider: azure
docs: https://learn.microsoft.com/en-us/azure/templates/
common:                                  # what every type of the file gets unless it sets its own
  name_from: [_.name]
  attributes: {name: _.name, location: location, tags: tags}
types:
  Microsoft.Compute/disks:
    docs: https://learn.microsoft.com/en-us/azure/templates/microsoft.compute/disks
    type: azurerm_managed_disk
    attributes:
      storage_account_type: sku.name
      disk_size_gb: properties.diskSizeGB
      create_option: properties.creationData.createOption
    placement: {zone: [zones.0]}
```

`common` takes `attributes`, `references` and `name_from`.

Each entry under `types` has these fields:

| Field | Meaning |
| --- | --- |
| `docs` | The provider's page for the type. Required |
| `type` | The canonical type, a Terraform resource type name. Required |
| `type_choice` | Another canonical type for some `values` of a property, or whenever it is set (`{path: DBClusterIdentifier, present: aws_rds_cluster_instance}`) |
| `mode` | `managed` (default), or `data` for something that is only looked up |
| `name_from` | Properties holding a display name, tried in order |
| `attributes` | Canonical attribute names and where each value comes from, see below |
| `references` | Properties whose text names another resource of the stack by its cloud name: `{path: SubnetId, type: aws_subnet, attribute: subnet_id}`. A value that comes from a resource of the template, such as a `Ref`, links to that resource without an entry |
| `placement` | Properties holding the `region`, `zone`, `network` and `subnet` |
| `children` | Extra resources made from a property, one for each item of `each`, linked back through `link`. Terraform writes these as resources of their own, such as target group attachments |
| `count` | A property that repeats the resource |
| `rest` | Keep every other property too, its name in snake case, for types without a cost model. Properties that may hold a secret are left out. It can be set for the whole file |

`free` lists types that cost nothing and are not worth showing.

Names of Azure types and properties are compared without case. A path that starts with `_` is a
fact worked out in `parsers/azure/facts.py`, such as whether a machine runs Linux, or, for
CloudFormation, by the parser.

A property path is written `A.B.0.C`. `*` takes every item of a list, `.` is the item itself, and
a path starting with `^` is read from the resource instead of the item. An attribute takes one of
these forms:

| Form | Value |
| --- | --- |
| `InstanceType` | The property |
| `[ImageId, LaunchTemplate.ImageId]` | The first of these that is set |
| `{value: default}` | A constant. It is shown as a default |
| `{from: Size, as: number}` | The property read as `number`, `bool`, `text`, `list` or `json`. Templates often write numbers as text. `default` is the provider's documented value when the property is not set and Terraform's default is another |
| `{from: Class, values: {STANDARD: standard}, otherwise: as_is}` | The property looked up in a table. `otherwise` says what an unlisted value becomes: itself (`as_is`), nothing (`drop`) or an unknown (`unknown`) |
| `{from: sku.tier, values: {...}, default: Hot}` | The same, with the value the service uses when the property is not set. `values` can be left out. `missing: <reason>` instead of `default` makes it an unknown with that reason |
| `{tags: Tags}` | A list of `Key` and `Value` pairs as a map |
| `{object: {volume_size: Ebs.VolumeSize}}` | A nested block |
| `{each: BlockDeviceMappings, object: {...}}` | One nested block for each item of a list |
| `{hook: root_volume, reads: [BlockDeviceMappings]}` | A Python function, for CloudFormation in `parsers/cloudformation/hooks.py`, for a shape that no other form can express. `reads` lists every property it uses |

A value that is not known stays unknown through every form, with its reason.

### Check a mapping

Every type name, property path and kind of value is compared with the resource schemas the
provider publishes, so a typing error fails a test.

For Azure the names are in `packages/core/tests/parsers/azure/schema_names.jsonl`, from
[bicep-types-az](https://github.com/Azure/bicep-types-az). Add the names a new path needs, then run
`uv run pytest packages/core/tests/parsers/azure/test_mappings.py`.

For AWS the names are cut out of the schemas into
`packages/core/tests/fixtures/cloudformation/schema_names.json`. After you add a type, make that
file again:

```sh
curl -O https://schema.cloudformation.us-east-1.amazonaws.com/CloudformationSchema.zip
unzip -q CloudformationSchema.zip -d /tmp/schemas
uv run python tools/cloudformation_names.py /tmp/schemas
uv run pytest packages/core/tests/parsers/cloudformation/test_mappings.py
```

The canonical type needs a cost model or an entry in `free.yaml`. A type that has neither is listed
in `types_without_price.txt` next to the names. It is shown in the diagram as not priced.
