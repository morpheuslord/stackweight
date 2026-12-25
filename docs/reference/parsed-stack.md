# ParsedStack format

`ParsedStack` is what Stackweight knows about a stack after reading its code, in the same form for
every format. It is the output of every parser and what the [scan
agent](../getting-started/agent.md) sends to the server. It contains resolved resources, edges,
unknowns and file and line references, not the files themselves.

## Make one and read it

```sh
stackweight parse ./infra --out stack.json
```

Every command that takes a stack also takes this file: `stackweight estimate stack.json --prices ...`.
Parse once where the code is, and use the result anywhere. Options that belong to parsing, such as
`--var`, must be given to `parse`.

The file is JSON. With [jq](https://jqlang.org/):

```sh
jq -r '.resources[] | [.address, .placement.region.value] | @tsv' stack.json  # what is there
jq -r '.unknowns[] | [.address, .attribute, .reason] | @tsv' stack.json       # what is missing
jq -r '.warnings[] | [.code, .message] | @tsv' stack.json                     # what went wrong
```

This is a resource, one of the servers of the [Terraform guide](../getting-started/terraform.md), with
some attributes and origins left out:

```json
{
  "address": "aws_instance.api[0]",
  "type": "aws_instance",
  "name": "api",
  "mode": "managed",
  "provider": "aws",
  "attributes": {
    "ami": {
      "source": "unknown",
      "reason": "data source requires live lookup: aws_ami",
      "value": "${data.aws_ami.linux.id}"
    },
    "instance_type": {
      "origin": {"file": "main.tf", "line": 44},
      "reason": null,
      "source": "default",
      "value": "t4g.small"
    }
  },
  "placement": {
    "region": {"source": "override", "value": "eu-west-1"},
    "zone": {"source": "derived", "value": "eu-west-1a"},
    "network_id": {"source": "derived", "value": "aws_vpc.main"},
    "subnet_id": {"source": "derived", "value": "aws_subnet.private[\"a\"]"}
  },
  "source_ref": {"file": "main.tf", "line": 44}
}
```

### What it can reveal

Attributes hold their values, whatever they are. A start script that Terraform reads with `file()` into
`user_data` is an attribute value, and so is a password written into the code or given as a variable.
Only the values of Kubernetes Secrets are left out. Look through the file before you give it to
somebody, and keep it where you would keep the code.

## Top level

| Field | Type | Meaning |
| --- | --- | --- |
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
| `inventory` | InventoryStats | `files_total`, `files_parsed`, `files_skipped`, and `config_tasks`, the Ansible tasks that create nothing in a cloud |
| `warnings` | list of StackWarning | Problems that did not stop the parse: `code`, `message` and `origin`, the file and line when known. The guide of each format lists its codes |

Unknown fields are rejected when a `ParsedStack` is read.

## Resource

| Field | Meaning |
| --- | --- |
| `address` | Unique address, for example `module.app.aws_instance.api[0]`; `[*]` marks an instance whose count is unknown |
| `provider` | `aws`, `azure`, `gcp`, `kubernetes`, `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `rediscloud`, `snowflake`, `databricks`, or `outside` for a service that no code declares |
| `type`, `name`, `mode` | Terraform type name, block name, `managed` or `data` |
| `attributes` | Map of attribute name to AttrValue |
| `placement` | `region`, `zone`, `network_id`, `subnet_id`, each an AttrValue |
| `conditional` | True when a condition decides whether the resource exists |
| `derived_from` | Parent address for resources implied by another one |
| `source_ref` | File and line of the block |
| `deployment` | The deployment that declares it, when there are several |

Kubernetes objects have the types of Terraform's Kubernetes provider, such as
`kubernetes_deployment`, however they were declared. Their attributes are what decides cost and
load, not the whole manifest: `replicas`, `pod_cpu_request`, `pod_memory_request_gib`,
`pod_cpu_limit`, `node_selector`, `tolerations` and so on. When the stack has no cluster for them,
the parser adds one resource, `kubernetes.kubernetes_cluster.cluster`, whose fillable unknowns
(`cloud`, `region`, `node_type`) say what they run on.

## Deployment, DeploymentLink and Overlap

A system can have [several deployments](../getting-started/deployments.md), in any mix of formats
and clouds.

| Field of a Deployment | Meaning |
| --- | --- |
| `name`, `root`, `framework` | Its name in the system, the folder or file it was read from, and its format |
| `providers` | The clouds its resources are on, the largest first |
| `platform` | What a Kubernetes deployment runs on: `eks`, `aks`, `gke` or `self_managed`, when known |
| `role` | `live`, or `copy` for a test or staging copy, which is never added to the live total |
| `copy_of` | The deployment a copy stands for; `null` for the whole system |
| `kept_from` | The version it was carried over from, when it could not be read this time |

A DeploymentLink has `source`, `target`, the `attribute` that names the target, and the `reason`. An
Overlap has the `address` that counts, the `others` that declare the same thing, the `reason`, and
`decided`: whether a person chose the owner.

## AttrValue

| Field | Meaning |
| --- | --- |
| `value` | The JSON value. When `source` is `unknown` it is `null`, or the expression as text (`"${aws_vpc.main.id}"`) |
| `source` | Where the value came from, see below |
| `reason` | Required for `assumed` and `unknown` |
| `origin` | `file` and `line`, when known |

| Source | The value came from |
| --- | --- |
| `code` | The code itself |
| `variable` | A variable file, such as `terraform.tfvars`, or a variable of an Ansible playbook |
| `default` | A default: of a variable in the code, or of the provider |
| `override` | A value given for this run, such as `--var`, or a scenario |
| `assumed` | An assumption. `reason` says which |
| `derived` | Another resource, such as the zone of the subnet an instance is in |
| `hidden` | A hidden-cost rule of the catalog |
| `usage` | A usage figure |
| `unknown` | Nowhere. `reason` says why |

`hidden` and `usage` appear in the inputs of an estimate, not in a parsed file.

## Edge

Serialised with `from` and `to`. `kind` is `reference`, `network`, `placement`,
`security_group`, `data_flow` or `derived`; `attribute` names the attribute that made the
link, when there is one.

## UnknownRecord

| Field | Meaning |
| --- | --- |
| `address`, `attribute` | What is unknown; `attribute` is `count` for an unknown instance count, and `placement.region` with no address when one value sets the region of every resource that has none |
| `reason` | Why, for example `variable has no value: api_count` |
| `fillable` | True when a user-supplied value can resolve it |
| `variable` | Set when the expression was exactly `var.<name>` |
| `depends_on_vars` | Every variable the expression read |

## JSON Schema

`stackweight schema export stack.schema.json` writes the schema of the version you have. This is the
full schema, generated from the models and checked in CI against the code:

```json
--8<-- "packages/core/src/stackweight/schema/parsed_stack.schema.json"
```
