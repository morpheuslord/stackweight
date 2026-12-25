# ParsedStack format

`ParsedStack` is the output of every parser and the payload the scan agent will send to the
server. It contains resolved resources, edges, unknowns and file and line references. It
never contains file contents.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | `"1.1"` | Format version. `"1.0"` is still read: it has no `frameworks` |
| `tool_version` | string | Stackweight version that produced it |
| `stack_kind` | `terraform`, `ansible`, `cloudformation`, `cdk`, `arm`, `bicep`, `kubernetes` or `mixed` | What was parsed; `mixed` is more than one format |
| `frameworks` | list of the formats above | Every format found in the stack |
| `deployments` | list of Deployment | The parts of the system that are deployed by themselves |
| `links` | list of DeploymentLink | What one deployment uses of another |
| `overlaps` | list of Overlap | Things two deployments declare; each is counted once |
| `outputs` | list of StackOutput | Values a root offers to others: `name`, `value`, `targets`, `deployment` |
| `states` | list of StateStore | Where each Terraform root keeps its state (`store`), and which data source reads one (`read_by`). Names only, never credentials |
| `created_at` | UTC timestamp | When it was produced |
| `resources` | list of Resource | Every resource instance |
| `edges` | list of Edge | Relationships between resources |
| `unknowns` | list of UnknownRecord | Values that could not be determined |
| `inventory` | InventoryStats | File counts |
| `warnings` | list of StackWarning | Problems that did not stop the parse |

Unknown fields are rejected when a `ParsedStack` is read.

## Resource

| Field | Meaning |
|---|---|
| `address` | Unique address, for example `module.app.aws_instance.api[0]`; `[*]` marks an instance whose count is unknown |
| `provider` | `aws`, `azure`, `gcp`, `kubernetes`, or a platform such as `cloudflare` |
| `type`, `name`, `mode` | Terraform type name, block name, `managed` or `data` |
| `attributes` | Map of attribute name to AttrValue |
| `placement` | `region`, `zone`, `network_id`, `subnet_id`, each an AttrValue |
| `conditional` | True when a condition decides whether the resource exists |
| `derived_from` | Parent address for resources implied by another one |
| `source_ref` | File and line of the block |
| `deployment` | The deployment that declares it, when there are several |

## Deployment, DeploymentLink and Overlap

A system can have [several deployments](../getting-started/deployments.md), in any mix of formats
and clouds.

| Field of a Deployment | Meaning |
|---|---|
| `name`, `root`, `framework` | Its name in the system, the folder or file it was read from, and its format |
| `providers` | The clouds its resources are on, the largest first |
| `platform` | What a Kubernetes deployment runs on: `eks`, `aks`, `gke` or `self_managed`, when known |
| `role` | `live`, or `copy` for a test or staging copy, which is never added to the live total |
| `copy_of` | The deployment a copy stands for; `null` for the whole system |
| `kept_from` | The version it was carried over from, when it could not be read this time |

A DeploymentLink has `source`, `target`, the `attribute` that names the target, and the `reason`. An
Overlap has the `address` that counts, the `others` that declare the same thing, the `reason`, and
`decided`: whether a person chose the owner.

Kubernetes objects have the types of Terraform's Kubernetes provider, such as
`kubernetes_deployment`, however they were declared. Their attributes are what decides cost and
load, not the whole manifest: `replicas`, `pod_cpu_request`, `pod_memory_request_gib`,
`pod_cpu_limit`, `node_selector`, `tolerations` and so on. When the stack has no cluster for them,
the parser adds one resource, `kubernetes.kubernetes_cluster.cluster`, whose fillable unknowns
(`cloud`, `region`, `node_type`) say what they run on.

## AttrValue

| Field | Meaning |
|---|---|
| `value` | The JSON value, or `null` when unknown |
| `source` | `code`, `variable`, `default`, `assumed`, `hidden`, `usage`, `override`, `unknown` or `derived` |
| `reason` | Required for `assumed` and `unknown` |
| `origin` | File and line, when known |

## Edge

Serialised with `from` and `to`. `kind` is `reference`, `network`, `placement`,
`security_group`, `data_flow` or `derived`; `attribute` names the attribute that made the
link, when there is one.

## UnknownRecord

| Field | Meaning |
|---|---|
| `address`, `attribute` | What is unknown; `attribute` is `count` for an unknown instance count, and `placement.region` with no address when one value sets the region of every resource that has none |
| `reason` | Why, for example `variable has no value: api_count` |
| `fillable` | True when a user-supplied value can resolve it |
| `variable` | Set when the expression was exactly `var.<name>` |
| `depends_on_vars` | Every variable the expression read |

## JSON Schema

The full schema, generated from the models and checked in CI against the code:

```json
--8<-- "packages/core/src/stackweight/schema/parsed_stack.schema.json"
```
