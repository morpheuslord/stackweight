# Production, staging and the rest

One code base is often deployed several times with other values: `prod.tfvars` and `staging.tfvars`,
`values-prod.yaml`, `overlays/prod`. The sizes and the scaling limits are usually in those files. No tool
loads them by itself, because a person names them when they deploy. So does Stackweight:

```sh
stackweight estimate infra --prices aws.jsonl.gz --env prod
```

One name picks the files of that environment in every format the code uses.

## An example

`infra/main.tf` has a group of servers that may not grow, unless a value says so:

```hcl
provider "aws" {
  region = "eu-west-1"
}

variable "servers_max" {
  default = 1
}

resource "aws_launch_template" "web" {
  instance_type = "t3.medium"
}

resource "aws_autoscaling_group" "web" {
  min_size         = 1
  max_size         = var.servers_max
  desired_capacity = var.servers_max > 1 ? 3 : 1

  launch_template {
    id = aws_launch_template.web.id
  }
}

resource "aws_autoscaling_policy" "cpu" {
  name                   = "cpu"
  autoscaling_group_name = aws_autoscaling_group.web.name
  policy_type            = "TargetTrackingScaling"

  target_tracking_configuration {
    target_value = 50

    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}
```

`infra/prod.tfvars` holds `servers_max = 12` and `infra/staging.tfvars` holds `servers_max = 2`. Without a
name, the code is read as it is and the files left out are named:

```text
$ stackweight estimate infra --prices aws.jsonl.gz
note: prod.tfvars and staging.tfvars are not in use. Pick one with --env prod. prod.tfvars sets max_size of aws_autoscaling_group.web to 12 (it is 1 now) and sets desired_capacity of aws_autoscaling_group.web to 3 (it is 1 now).
RESOURCE                   COMPONENT       CATEGORY     QUANTITY  MONTHLY USD
aws_autoscaling_group.web  instance_hours  fixed        730 hour        32.85
aws_autoscaling_group.web  root_volumes    fixed      8 GB-month         0.70
aws_autoscaling_group.web  cpu_credits     usage     0 vCPU-hour         0.00

Total: 33.55 USD per month
...
```

With one:

```text
$ stackweight estimate infra --prices aws.jsonl.gz --env prod
RESOURCE                   COMPONENT       CATEGORY     QUANTITY  MONTHLY USD
aws_autoscaling_group.web  instance_hours  fixed       2190 hour        98.55
aws_autoscaling_group.web  root_volumes    fixed     24 GB-month         2.11
aws_autoscaling_group.web  cpu_credits     usage     0 vCPU-hour         0.00

Total: 100.66 USD per month
...
```

`stackweight load` says it where it matters. This is a spike to eight times the load without a name:

```text
Breaks first: aws_autoscaling_group.web: CPU is over capacity from 00:30 for 36 min, needing 500% at the worst. It already has its maximum of 1 instance. prod.tfvars, which is not in use, sets max_size of aws_autoscaling_group.web to 12 (it is 1 now).
```

## Compare two environments

`--env-a` and `--env-b` read the same code twice, so one path is enough:

```text
$ stackweight compare infra --env-a staging --env-b prod --prices aws.jsonl.gz --load load.yaml
no change, $102 a month
The price is the same. The system now holds up to 1,920,000 users, up from 320,000.

A MONTH  WHAT                  WHY                WHERE
   0.00  web may grow further  max_size: 2 to 12  main.tf:13
   0.00  together
...
```

With two paths, `--env prod` reads both for production. An earlier version that did not have the
environment yet is read as it is.

## What belongs to an environment

| Format | Found |
| --- | --- |
| Terraform | `prod.tfvars` and `prod.tfvars.json` beside the code or in a folder such as `env/`, `environments/prod/` or `config/`. Names in the code: `terraform.workspace == "prod"`, a map read with `[terraform.workspace]` or `[var.environment]`, a file name with `${terraform.workspace}` in it |
| Helm | `values-prod.yaml`, `values.prod.yaml`, `values/prod.yaml`, `prod/values.yaml` |
| Kustomize | `overlays/prod`, and any folder of `environments/` or `envs/` |
| CloudFormation, SAM | Parameter files such as `shop-prod.parameters.json`, `parameters/prod.json`. The sections of `samconfig.toml`. A parameter such as `Environment` or `EnvType` with `AllowedValues` |
| CDK | The stages in `cdk.out`, and stacks named after an environment |
| ARM, Bicep | `main.parameters.prod.json`, `main.prod.bicepparam`, `parameters/prod.json`. A parameter such as `environment` with allowed values |
| Ansible | `inventories/prod/`, `inventories/prod.ini`, `environments/prod/` with their `group_vars`. A host group with `group_vars/prod.yml`. `vars/prod.yml` when a playbook reads `vars/{{ env }}.yml` |

- `prod` also finds `production` and `prd`. The same holds for `staging`, `stage` and `stg`, for `dev` and
  `development`, and for the other usual short names. Any other name (`eu-west`, `customer-a`) works as it is
  written.
- Files called `common`, `shared`, `global` or `base` in the same place are read first, under the
  environment's own.
- Where environments are folders of their own (`overlays/prod` and `overlays/staging`), only the one you
  pick is read. The rest of the code, which belongs to no environment, always is.
- A deployment that has no files for the environment is read as it is.
- A name that nothing has ends the command: `there is no environment called qa (there are: prod, staging)`.

What you name yourself still wins: `--var-file` (also `--values` or `-f`) goes over the environment's files,
and `--var` over everything.

### What is named and not read

Terragrunt and helmfile work out values when they run, and Stackweight runs nothing. Their environments are
named in a note. Write Terragrunt's inputs to a `.tfvars` file, or give the chart's own values file with
`--values`. The environments in the `context` of a `cdk.json` need `cdk synth` to be run for one of them.

## In a project

`stackweight scan` and `stackweight push` remember the name in `.stackweight/project`:

```sh
stackweight scan --env prod
```

Commit that file and every teammate, build and [pull request comment](pull-requests.md) reads the same
environment. The base and the stages of a system can differ. Give a deployment's name for one of them:

```sh
stackweight scan --env prod --env feed=staging
```

`stackweight config environment --unset` forgets it. A scan keeps the environment it was read for, so the history
shows it.

## In the web app

Choose a zip and the form lists the environments it finds; pick one, or none. The left side of a scan shows
which environment it was read for, and what the values that were left out would change about its size. Pick
another there and press **Scan the same code**: the same files are read again as a new scan, and both can be
compared. That needs a project that keeps uploaded files (its settings
have a switch for it). For a scan that came from a terminal, run `stackweight push --env prod` there.

With the API, send `environment=prod` with the upload. See [HTTP API](../reference/api.md).

## Secrets

Value files often hold passwords. They pass the same rules as the rest of the code: a password never leaves
the parser. Notes show the names of files and settings, and the numbers of size and scaling settings, and
nothing else of a file.
