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

### What is hidden

A secret is replaced by `***` before the result is written, sent or stored. The command line, the agent
and the server all do this, for every format:

| What | How it is recognised |
| --- | --- |
| Variables and parameters declared secret | `sensitive` or `ephemeral` in Terraform, and what its function `sensitive()` is given, `NoEcho` in CloudFormation, `securestring` and `secureObject` in ARM, `@secure()` in Bicep, `set_sensitive` of a `helm_release` |
| Values with a secret's name | `password`, `DB_PASSWORD`, `api_key`, `clientSecret`, `auth_token`, `connection_string` and the like, for variables, locals, attributes, environment variables, Helm values and Ansible variables, at any depth |
| Resources that hold a secret | The values of Kubernetes Secrets, `SecureString` parameters, Key Vault, Secrets Manager and Secret Manager secrets |
| Secrets inside a longer text | The login in an address, `Password=` in a connection string, `--password` in a command, private keys, and the tokens of AWS, GitHub, GitLab, Slack, Stripe and others |
| Scripts | `user_data`, `custom_data` and startup scripts become `(script hidden: 12 lines)` |
| Files read with `file()` | Secret values in JSON and YAML; any other text whole, also when the code trims it or puts it in another text |
| Ansible | Files and values encrypted with Ansible Vault are never read. Tasks with `no_log` keep no environment |
| Copies | A secret found in one place is hidden everywhere else in the result, warnings and reasons included. One of under 8 characters, or of plain words such as `change-me`, is hidden only where it is marked, since looking for it would hide ordinary text |

What decides the price and the links stays: sizes, regions, versions, names, ARNs, ids, private network
ranges and the host of an address. `postgres://app:hunter2@db.example.com:5432/shop` in a sensitive
variable becomes `postgres://***@db.example.com:5432/***`. Below a hidden script come the addresses,
ARNs, buckets and queues that it names, because the diagram needs them.

A secret that nothing marks as one can't be recognised, such as `COLOR = "hunter2"`. Declare the
variable `sensitive`, or give it a name that says what it is. To see everything a result holds, write it to
a file with `stackweight parse` or `stackweight agent scan --dry-run --out stack.json`.

Up to version 1.0.1 only Kubernetes Secrets, `NoEcho` and secure parameters were hidden. See
[what to do with older scans](../deploy/backups-and-upgrades.md#secrets-in-scans-from-101-and-earlier).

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
| `environments` | list of Environment | The environments the code has values for: `name`, `files` (names only), `deployment`, `status` (`picked`, `default`, `unused`), `setting` (the variable or parameter that takes the name), `unread` (why its values cannot be read) and `sets` (the counts and scaling settings its values would change). Left out when there are none. A deployment that was read for one has `environment` |
| `unknowns` | list of UnknownRecord | Values that could not be determined |
| `inventory` | InventoryStats | `files_total`, `files_parsed`, `files_skipped`, and `config_tasks`, the Ansible tasks that create nothing in a cloud |
| `warnings` | list of StackWarning | Problems that did not stop the parse: `code`, `message` and `origin`, the file and line when known. The guide of each format lists its codes |

Unknown fields are rejected when a `ParsedStack` is read.

## Resource

| Field | Meaning |
| --- | --- |
| `address` | Unique address, for example `module.app.aws_instance.api[0]`; `[*]` marks an instance whose count is unknown |
| `provider` | `aws`, `azure`, `gcp`, `kubernetes`, `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `rediscloud`, `snowflake`, `databricks`, `twingate`, `tailscale`, or `outside` for a service that no code declares |
| `type`, `name`, `mode` | Terraform type name, block name, `managed` or `data` |
| `attributes` | Map of attribute name to AttrValue. When a Terraform provider block sets tags for everything, `tags_all` (AWS) or `effective_labels` (Google Cloud) holds them with the resource's own |
| `placement` | `region`, `zone`, `network_id`, `subnet_id`, each an AttrValue. Regions have their short names: `westeurope` for a `location` of `West Europe` |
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
| `default` | A default: of a variable in the code, of the provider, or the region given with `--region` |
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
