# Parse a Terraform stack

Stackweight reads Terraform code and works out which resources it creates: how many, of what size,
in which region and linked to what. Every estimate and load check starts from that. It evaluates the
configuration itself. It never runs `terraform`, never reads your state and needs no cloud account.

OpenTofu code in `.tf` files is read in the same way, with `for_each` in `provider` blocks and
`enabled` in `lifecycle`.

## Try it

Save this as `shop/main.tf`: a network, a group of servers, a database and a bucket.

```hcl
terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "region" {
  type = string
}

variable "environment" {
  type    = string
  default = "staging"
}

variable "api_count" {
  type = number
}

locals {
  production = var.environment == "production"
}

provider "aws" {
  region = var.region
}

data "aws_ami" "linux" {
  most_recent = true
  owners      = ["amazon"]
}

resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "private" {
  for_each          = { a = 0, b = 1 }
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, each.value)
  availability_zone = "${var.region}${each.key}"
}

resource "aws_instance" "api" {
  count         = var.api_count
  ami           = data.aws_ami.linux.id
  instance_type = local.production ? "m7g.large" : "t4g.small"
  subnet_id     = aws_subnet.private[count.index % 2 == 0 ? "a" : "b"].id

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }
}

resource "aws_db_subnet_group" "main" {
  name       = "shop-${terraform.workspace}"
  subnet_ids = [for s in aws_subnet.private : s.id]
}

resource "aws_db_instance" "main" {
  engine               = "postgres"
  engine_version       = "16"
  instance_class       = local.production ? "db.m7g.large" : "db.t4g.medium"
  allocated_storage    = 100
  storage_type         = "gp3"
  multi_az             = local.production
  db_subnet_group_name = aws_db_subnet_group.main.name
}

resource "aws_s3_bucket" "media" {
  bucket = "shop-media-${terraform.workspace}"
}
```

Parse it:

```console
$ stackweight parse shop --out shop.json
wrote shop.json: 8 resources, 7 unknowns, 0 warnings
```

The result is a [`ParsedStack`](../reference/parsed-stack.md) file. The line above is only its
summary. To see what could not be known, read `unknowns` from the file, here with
[jq](https://jqlang.org/):

```console
$ jq -r '.unknowns[] | "\(.address // "the stack"): \(.reason)"' shop.json | sort -u
aws_instance.api[*]: data source requires live lookup: aws_ami
aws_instance.api[*]: variable has no value: api_count
aws_subnet.private["a"]: variable has no value: region
aws_subnet.private["b"]: variable has no value: region
the stack: variable has no value: api_count
the stack: variable has no value: region
```

Two variables have no value. Give both:

```console
$ stackweight parse shop --out shop.json --var region=eu-west-1 --var api_count=2
wrote shop.json: 9 resources, 2 unknowns, 0 warnings
$ jq -r '.resources[].address' shop.json
aws_db_instance.main
aws_db_subnet_group.main
aws_instance.api[0]
aws_instance.api[1]
aws_s3_bucket.media
aws_subnet.private["a"]
aws_subnet.private["b"]
aws_vpc.main
data.aws_ami.linux
```

The two unknowns left are the image ids of the servers, which only AWS can look up. They change
nothing in the price.

`stackweight estimate`, `evaluate`, `load`, `compare` and `access` take the directory and the same
options, so you need no file in between. Fetch the prices of the region once (see
[Estimate monthly cost](estimate.md#fetch-public-list-prices)) and price the stack:

```console
$ stackweight prices fetch aws --region eu-west-1 --service AmazonEC2 --service AmazonRDS \
    --service AmazonS3 --service AmazonVPC --service AWSDataTransfer --out aws.jsonl.gz
$ stackweight estimate shop --prices aws.jsonl.gz --var region=eu-west-1 --var api_count=2
note: environment=production is not in use. Pick one with --env production.
RESOURCE              COMPONENT            CATEGORY      QUANTITY  MONTHLY USD
aws_db_instance.main  instance_hours       fixed         730 hour        50.37
aws_db_instance.main  storage              fixed     100 GB-month        12.70
aws_db_instance.main  backup_storage       usage       0 GB-month         0.00
aws_db_instance.main  cpu_credits          usage      0 vCPU-hour         0.00
aws_instance.api[0]   instance_hours       fixed         730 hour        13.43
aws_instance.api[0]   cpu_credits          usage      0 vCPU-hour         0.00
aws_instance.api[0]   root_volume_storage  hidden     30 GB-month         2.64
aws_instance.api[1]   instance_hours       fixed         730 hour        13.43
aws_instance.api[1]   cpu_credits          usage      0 vCPU-hour         0.00
aws_instance.api[1]   root_volume_storage  hidden     30 GB-month         2.64
aws_s3_bucket.media   get_requests         usage   100000 request         0.04
aws_s3_bucket.media   put_requests         usage    10000 request         0.05
aws_s3_bucket.media   standard_storage     usage      10 GB-month         0.23

Total: 95.53 USD per month
Range: 95.21 to 111.21 USD per month
  of which worked out: $0.32, between $0.00 and $16.00
Coverage: 100% of resources (0 priced, 4 with assumptions, 6 free, 0 not priced, 0 excluded)
Worked out, as nobody gave the figure:
  get_requests_per_month of aws_s3_bucket.media ($0.04): Assumed, light use: 100,000 objects read a month
  put_requests_per_month of aws_s3_bucket.media ($0.05): Assumed, light use: 10,000 objects written a month
  stored_bytes of aws_s3_bucket.media ($0.23): Assumed, light use: 10 GB stored
Prices: aws aws-20261225T163441Z-0e861cefaf0d
```

These are the AWS list prices of 25 December 2026. The code cannot say how much is stored
in the bucket, so it is priced for a light use. [Usage figures](estimate.md#usage-figures) says how to give your own. The note is there because the code asks for
an environment called `production`: see [Production, staging and the rest](environments.md).

## Give variables their values

A variable gets its value from the last of these that has one, in Terraform's own order:

1. its `default`;
2. `terraform.tfvars`, then `terraform.tfvars.json`;
3. `*.auto.tfvars` and `*.auto.tfvars.json`, in the order of their names;
4. files given with `--var-file`, in the order given;
5. `--var name=value`.

`TF_VAR_` environment variables are not read. The files in the stack's directory are found by
themselves. Any other file, such as one per environment, is named with `--var-file`, or with
`--env production` ([Production, staging and the rest](environments.md)). Save this as
`shop/production.tfvars`:

```hcl
region      = "eu-west-1"
environment = "production"
api_count   = 4
```

```console
$ stackweight estimate shop --prices aws.jsonl.gz --var-file production.tfvars --workspace production
...
Total: 573.24 USD per month
...
```

`--var-file` takes a path from where you are, or one inside the stack's directory, as here. Repeat it
for several files. A list or a map for `--var` is written as JSON:

```sh
stackweight parse shop --out shop.json --var 'zones=["eu-west-1a","eu-west-1b"]'
```

`--workspace` is the value of `terraform.workspace`, `default` when you leave it out. It does not
choose a variable file: name that yourself.

A `--var` for a variable that the code does not declare changes nothing, and a warning names it:

```text
warning: nothing in the code takes a value for regoin, so the one given is not used
```

## Several roots, and shared modules

Give the directory that holds everything the code uses. A module at `../../modules/app` is outside
`envs/production`, so parsing that directory alone finds nothing in it:

```text
module.app	source	module source outside stack: ../../modules/app
```

Parse the directory above both. Every directory that no other one uses as a module is a root of its
own, and each address starts with its path: `envs/production:module.app.aws_instance.web[0]`. All
roots count as parts of one live system. To leave a test environment out of the total, add
`--copy staging`. [Several deployments, one system](deployments.md) explains both.

Modules from a registry or from git are read when they are in `.terraform/modules`. `terraform init`
puts them there, and so does `terraform get`, which needs no cloud credentials:

```sh
cd shop && terraform get && cd ..
stackweight parse shop --out shop.json
```

In a zip, include that folder. Provider plugins and state files are not needed.

## What the parser supports

- Variables with types, `optional()` attributes and defaults, and files as listed above.
- Locals, string templates, arithmetic, conditionals, `for` expressions, splats and the functions
  below.
- `count`, `for_each` and `dynamic` blocks, with Terraform's instance addresses.
- Local modules, and registry or git modules vendored under `.terraform/modules`.
- Provider regions, including aliases.
- Override files (`override.tf`, `*_override.tf`) and `.tf.json`.
- `terraform_remote_state`, when the root that writes that state is in the same upload. See
  [What joins the deployments](deployments.md#what-joins-the-deployments).

`file()` and `templatefile()` read only files inside the stack. Terragrunt configuration and
`.tofu` files are not read.

The values of `sensitive` variables, what `sensitive()` marks, passwords, keys and start scripts never
reach the result. See [What is hidden](../reference/parsed-stack.md#what-is-hidden).

These functions are evaluated. Any other one leaves the value unknown, with the reason
`function not supported: <name>`:

| Kind | Functions |
| --- | --- |
| Numbers | `abs`, `ceil`, `floor`, `log`, `max`, `min`, `parseint`, `pow`, `signum`, `sum` |
| Text | `chomp`, `endswith`, `format`, `formatlist`, `indent`, `join`, `lower`, `regex`, `regexall`, `replace`, `split`, `startswith`, `strcontains`, `strrev`, `substr`, `title`, `trim`, `trimprefix`, `trimspace`, `trimsuffix`, `upper` |
| Collections | `alltrue`, `anytrue`, `chunklist`, `coalesce`, `coalescelist`, `compact`, `concat`, `contains`, `distinct`, `element`, `flatten`, `index`, `keys`, `length`, `lookup`, `matchkeys`, `merge`, `one`, `range`, `reverse`, `setintersection`, `setproduct`, `setsubtract`, `setunion`, `slice`, `sort`, `transpose`, `values`, `zipmap` |
| Encoding | `base64decode`, `base64encode`, `csvdecode`, `jsondecode`, `jsonencode`, `md5`, `sha1`, `sha256`, `urlencode`, `yamldecode`, `yamlencode` |
| Networks | `cidrhost`, `cidrnetmask`, `cidrsubnet`, `cidrsubnets` |
| Files and paths | `basename`, `dirname`, `file`, `fileexists`, `templatefile` |
| Types and the rest | `can`, `nonsensitive`, `sensitive`, `tobool`, `tolist`, `tomap`, `tonumber`, `toset`, `tostring`, `try`, `type`, `timestamp`, `uuid` |

## Unknowns

When a value depends on something the code does not contain (a variable with no value, a
data source that needs a live lookup, a module whose source was not included), the
attribute is recorded as unknown with the reason. Nothing is guessed. A `count` that cannot be
evaluated gives a single placeholder instance such as `aws_instance.api[*]` instead of zero
resources, and an estimate prices one of them.

A few data sources have values the catalog can state without a lookup, such as
`aws_region` (the provider's region) and the zone names of some regions. Those values, and
everything computed from them, are marked `assumed` with the reason. See
[data source assumptions](../reference/catalog.md#free-types-edges-and-data-source-assumptions).

| Reason | What to do |
| --- | --- |
| `variable has no value: X` | Give `--var X=...`, or name the file that holds it with `--var-file` |
| `provider region not set` | The region comes from your shell or your profile, which are not read. Give `--region eu-west-1`, or write `region` in the `provider` block |
| `module source not included: ...` | Run `terraform get` in that directory, or add `.terraform/modules` to the zip |
| `module source outside stack: ...` | Give the directory that holds both the root and the module |
| `file not included in stack: ...`, `path outside stack` | Add the file, or give the directory above it |
| `data source requires live lookup: ...` | Often nothing: an image id changes no price. When it decides a size or a count, use a variable |
| `function not supported: ...` | Set the value with a scenario, see below |
| `count` or `for_each` of a `module.name[*]` | Give the variable a value. Until then, everything in the module is counted once |
| `known after apply: ...` | Nothing. The provider decides the value while it applies. The link to the resource is kept |

The region is the one to look at first: without it, nothing in that provider has a price, and the
estimate says `region_unknown`. For code with an empty `provider "aws" {}`, give it once:

```sh
stackweight estimate ./infra --prices aws.jsonl.gz --region eu-west-1
```

It counts only where the code says no region. With several clouds, name the cloud and repeat it:
`--region aws=eu-west-1 --region gcp=europe-west1`. `parse`, `evaluate`, `load` and `compare` take it too.

A value that no variable reaches can be set for one run, by address, with a
[scenario](load.md#scenarios) in `evaluate` and `load`:

```yaml
name: with sizes
attribute_fills:
  "aws_instance.api[0]": {instance_type: t4g.small}
```

In the web app, the Unknowns list of a scan has a field for each value that can be filled in.

## Warnings

Problems with the files do not stop the parse. The rest is still read. `estimate`, `evaluate`, `load`
and `compare` print those that leave something out, and the coverage counts what is missing. All of
them are in `warnings` of the parsed file:

```sh
jq -r '.warnings[] | "\(.code): \(.message)"' shop.json
```

| Warning | Meaning |
| --- | --- |
| `hcl_syntax` | A file has a syntax error, so nothing in that file is counted. `origin` has the file and the line |
| `unreadable_file` | A file could not be read. Mostly it is saved as UTF-16 or is larger than 5 MiB |
| `link_not_followed` | A file or folder is a symbolic link. Links are not followed, so put the file itself there |
| `declared_twice` | Two blocks have the same name, which Terraform refuses. Only one of them is counted |
| `override_unmatched` | An override file changes a block that does not exist |
| `reference_cycle`, `module_cycle` | Values or modules that need each other |
| `module_missing` | The folder of a module is not there or outside the one that was read, so nothing it makes is counted |
| `module_argument_unknown` | A module is given an argument that it has no variable for, which Terraform refuses. The name has a typo, or a file of the module is missing |
| `unsupported_provider` | Resources of a provider that is not covered. They are left out |
| `unknown_parameter` | A `--var` for a variable that the code does not declare |
| `var_file_missing`, `var_file_outside_stack` | A `--var-file` was not found or not used |
| `var_file_unreadable` | A file with values has a mistake in it. The message says what and where. None of its values is used |
| `var_file_unused` | A `--var-file` is for a format that the stack does not have, such as a `.tfvars` file beside CloudFormation alone |

`parse` ends with exit code 1 and `no infrastructure code found` when the directory has no `.tf` or
`.tf.json` file. See the [command-line reference](../reference/cli.md#stackweight-parse) for the
other codes and every option.

## From Python

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

options = ParseOptions(var_overrides={"region": "eu-west-1", "api_count": 2})
stack = TerraformParser().parse(Path("shop"), options)

for resource in stack.resources:
    print(resource.address, resource.type, resource.placement.region.value)

for unknown in stack.unknowns:
    print(unknown.address, unknown.attribute, unknown.reason)
```

`stack.to_canonical_json()` returns the `ParsedStack` as compact, sorted JSON. Its schema
is published with `stackweight schema export`. The
[Python API reference](../reference/python-api.md) has the rest.

## Next

- [Estimate monthly cost](estimate.md): prices, usage figures, discounts and how to read the result.
- [Evaluate load and bottlenecks](load.md): what the stack holds, and what a spike does to it.
- [Compare two versions](compare.md): what a change to the code costs.
