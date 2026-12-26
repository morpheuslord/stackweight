# Parse an Ansible stack

The Ansible parser reads playbooks, roles, inventories and variable files and works out
which cloud resources the tasks create. It never runs `ansible-playbook` and never calls a
cloud API. Each mapped module becomes the same canonical resource type the Terraform parser
uses (`amazon.aws.ec2_instance` becomes `aws_instance`), so an Ansible stack is priced, sized
and drawn by the same catalog as a Terraform one.

## Try it

Save this as `shop-ansible/site.yml`: a network, servers in two zones and a database.

```yaml
- name: Shop
  hosts: localhost
  gather_facts: false
  vars:
    region: eu-west-1
    db_class: db.t4g.medium
  module_defaults:
    group/aws:
      region: "{{ region }}"
  tasks:
    - name: Network
      amazon.aws.ec2_vpc_net:
        name: shop
        cidr_block: 10.0.0.0/16
      register: vpc

    - name: Subnets
      amazon.aws.ec2_vpc_subnet:
        vpc_id: "{{ vpc.vpc.id }}"
        cidr: "10.0.{{ index }}.0/24"
        az: "{{ region }}{{ item }}"
      loop: [a, b]
      loop_control:
        index_var: index
      register: subnets

    - name: API servers
      amazon.aws.ec2_instance:
        name: "api-{{ item }}"
        image_id: "{{ image_id }}"
        instance_type: "{{ api_type }}"
        vpc_subnet_id: "{{ subnets.results[item % 2].subnet.id }}"
        volumes:
          - device_name: /dev/sda1
            ebs: {volume_size: 30, volume_type: gp3}
        tags: {role: api}
      loop: "{{ range(api_count | int) | list }}"

    - name: Database subnets
      amazon.aws.rds_subnet_group:
        name: shop
        description: Both zones
        subnets: "{{ subnets.results | map(attribute='subnet.id') | list }}"

    - name: Database
      amazon.aws.rds_instance:
        db_instance_identifier: shop
        engine: postgres
        engine_version: "16"
        db_instance_class: "{{ db_class }}"
        allocated_storage: 100
        storage_type: gp3
        db_subnet_group_name: shop

    - name: Install the app
      ansible.builtin.package:
        name: nginx
```

Parse it:

```console
$ stackweight parse shop-ansible --out shop.json
wrote shop.json: 6 resources, 8 unknowns, 0 warnings
```

Three variables are not defined, so the servers are one placeholder, `aws_instance[*]`. The result is
a [`ParsedStack`](../reference/parsed-stack.md) file. Read its `unknowns` to see what is missing, here
with [jq](https://jqlang.org/):

```console
$ jq -r '.unknowns[] | select(.address == null) | .reason' shop.json
undefined variable: api_count
undefined variable: api_type
undefined variable: image_id
```

Give the two that decide the price, and price the stack. The image id changes nothing in it, so it can
stay unknown.

```console
$ stackweight prices fetch aws --region eu-west-1 --service AmazonEC2 --service AmazonRDS \
    --service AmazonVPC --out aws.jsonl.gz
$ stackweight estimate shop-ansible --prices aws.jsonl.gz \
    --extra-var api_count=2 --extra-var api_type=t4g.small
RESOURCE                                  COMPONENT            CATEGORY      QUANTITY  MONTHLY USD
ansible.site.api_servers.aws_instance[0]  instance_hours       fixed         730 hour        13.43
ansible.site.api_servers.aws_instance[0]  cpu_credits          usage      0 vCPU-hour         0.00
ansible.site.api_servers.aws_instance[0]  root_volume_storage  hidden     30 GB-month         2.64
ansible.site.api_servers.aws_instance[1]  instance_hours       fixed         730 hour        13.43
ansible.site.api_servers.aws_instance[1]  cpu_credits          usage      0 vCPU-hour         0.00
ansible.site.api_servers.aws_instance[1]  root_volume_storage  hidden     30 GB-month         2.64
ansible.site.database.aws_db_instance     instance_hours       fixed         730 hour        50.37
ansible.site.database.aws_db_instance     storage              fixed     100 GB-month        12.70
ansible.site.database.aws_db_instance     backup_storage       usage       0 GB-month         0.00

Total: 95.21 USD per month
Range: 95.21 to 95.21 USD per month
Coverage: 100% of resources (0 priced, 3 with assumptions, 6 free, 0 not priced, 0 excluded)
Prices: aws aws-20261225T164830Z-a04da31d5370
```

These are the AWS list prices of 25 December 2026. The task that installs a package is counted as
configuration and costs nothing. [Estimate monthly cost](estimate.md) explains the output, the prices
and the usage figures that a bucket or a queue needs.

`stackweight evaluate`, `load`, `compare` and `access` take the directory and the same options.

## Give variables their values

Values are found where Ansible looks for them, so most stacks need no option:

- `group_vars` and `host_vars`, next to the playbook and next to the inventory;
- the inventory that `ansible.cfg` names, or else a file or folder called `inventory`, `inventories` or
  `hosts`, next to the playbook or in a folder above it;
- the `vars` and `vars_files` of the play, role defaults, and the rest of the list below.

`--extra-var key=value` wins over all of them, like `-e` of `ansible-playbook`. Repeat it for several.
A list or a map is written as JSON: `--extra-var 'zones=["a","b"]'`. It takes no file (`@vars.yml`);
put those values in `group_vars/all.yml`:

```yaml
api_count: 2
api_type: t4g.small
```

An extra variable that no task reads changes nothing and gives no message, as in Ansible. `--var-file` and
`--var` are for the other formats: they change nothing here, and a `--var` gets a warning.

When the region comes from your shell or your profile, no task says it, and the estimate shows
`region_unknown: region not set in the task`. Give it with `--region eu-west-1`.

A play is read for the first host of its `hosts` pattern, as cloud tasks normally run once, on
`localhost`. When each environment has its own inventory, name the one to use in `ansible.cfg`.
Without that, everything under `inventory`, `inventories` or `hosts` is read together.

## Addresses

Addresses read `ansible.<playbook>.<task name>.<type>`, with the loop index or count
position in brackets: the task `API servers` in `site.yml` looping twice gives
`ansible.site.api_servers.aws_instance[0]` and `[1]`. Playbooks pulled in with
`import_playbook` keep the importing playbook's name. Use these addresses in a usage file, a
scenario or a load definition.

## What the parser supports

- Variables with Ansible's precedence, all levels of it: role defaults, inventory, `group_vars`,
  `host_vars`, play `vars` and `vars_files`, role `vars`, block and task `vars`, `include_vars`,
  `set_fact`, role parameters, the `vars` of an include, then extra vars.
- Jinja templates in a sandbox, with Jinja's and Ansible's filters and tests that need no
  live system (`combine`, `product`, `subelements`, `is version`, `is match`). A registered
  result is taken to have succeeded.
- `loop` and `with_items`, `with_list`, `with_dict`, `with_together`, `with_nested`,
  `with_subelements`, `with_sequence`, `with_indexed_items` and `with_flattened`. Other
  lookups are not run.
- `when`, `register`, `module_defaults` (including
  `group/aws`), roles with their dependencies, `include_role` and `import_role` (with
  `tasks_from`, `vars_from`, `defaults_from` and `public`), and `import_tasks` and
  `include_tasks` with a plain file name. A loop on an include runs it once for each item.
- Tasks with `state: absent` remove something, so they make no resource. Tasks tagged `never`, tasks with
  `check_mode: true` and what comes after `meta: end_play` do not run, so they make none either.
- Handlers and `rescue` sections are not run. A cloud module in a handler gets a warning.
- Files encrypted with Ansible Vault are not read; values that depend on them stay unknown.
- Variables with a secret's name, such as `db_password`, are shown as `***`, and so is the
  environment of a task with `no_log`. See
  [What is hidden](../reference/parsed-stack.md#what-is-hidden).

## Modules covered

Tasks of other modules are configuration tasks: they are counted, not priced. A module of a
covered collection that has no mapping is reported with the warning
`ansible_module_not_mapped`. Short names (`ec2_instance`) work too.

| Module | Resource type |
| --- | --- |
| `amazon.aws.ec2_instance` | `aws_instance` (`exact_count` or `count` gives one per instance; the root volume is the one at `/dev/xvda` or `/dev/sda1`, or else the first; `name` is the `Name` tag) |
| `amazon.aws.ec2_vpc_net` | `aws_vpc` |
| `amazon.aws.ec2_vpc_subnet` | `aws_subnet` |
| `amazon.aws.ec2_vpc_igw` | `aws_internet_gateway` |
| `amazon.aws.ec2_eip` | `aws_eip` |
| `amazon.aws.ec2_vpc_nat_gateway` | `aws_nat_gateway`, plus the `aws_eip` the module makes when it is given no address |
| `amazon.aws.ec2_vpc_route_table` | `aws_route_table`, plus one `aws_route_table_association` per subnet |
| `amazon.aws.ec2_security_group` | `aws_security_group` |
| `amazon.aws.elb_application_lb` | `aws_lb`, plus one `aws_lb_listener` per listener (a listener has no zone or subnet of its own) |
| `amazon.aws.rds_instance` | `aws_db_instance` (`source_db_instance_identifier` makes a read replica of that instance), or `aws_rds_cluster_instance` for an Aurora engine |
| `amazon.aws.rds_cluster` | `aws_rds_cluster` |
| `amazon.aws.rds_subnet_group` | `aws_db_subnet_group` |
| `amazon.aws.s3_bucket` | `aws_s3_bucket` |
| `amazon.aws.lambda` | `aws_lambda_function` |
| `amazon.aws.lambda_event` | `aws_lambda_event_source_mapping` |
| `amazon.aws.cloudwatchlogs_log_group` | `aws_cloudwatch_log_group` |
| `amazon.aws.ec2_ami_info` | `aws_ami` (data source) |
| `amazon.aws.ec2_launch_template` | `aws_launch_template` |
| `amazon.aws.autoscaling_group` | `aws_autoscaling_group` |
| `amazon.aws.cloudwatch_metric_alarm` | `aws_cloudwatch_metric_alarm` |
| `community.aws.ec2_launch_template` | `aws_launch_template` |
| `community.aws.autoscaling_policy` | `aws_autoscaling_policy` |
| `community.aws.autoscaling_scheduled_action` | `aws_autoscaling_schedule` |
| `community.aws.elb_target_group` | `aws_lb_target_group`, plus one `aws_lb_target_group_attachment` per entry of `targets` |
| `community.aws.elb_target` | `aws_lb_target_group_attachment` |
| `community.aws.elasticache` | `aws_elasticache_cluster` (the module's defaults apply: `memcached`, `cache.t2.small`, one node) |
| `community.aws.elasticache_subnet_group` | `aws_elasticache_subnet_group` |
| `community.aws.cloudfront_distribution` | `aws_cloudfront_distribution` (an origin whose `domain_name` reads a registered result links to that resource) |
| `community.aws.s3_lifecycle` | `aws_s3_bucket_lifecycle_configuration` |
| `community.aws.eks_cluster` | `aws_eks_cluster` |
| `community.aws.eks_nodegroup` | `aws_eks_node_group` |
| `community.aws.sqs_queue` | `aws_sqs_queue` (`queue_type: fifo` is a FIFO queue) |
| `community.aws.dynamodb_table` | `aws_dynamodb_table` (the module's defaults apply: provisioned, one unit each way) |
| `community.aws.ecs_cluster` | `aws_ecs_cluster`, plus `aws_ecs_cluster_capacity_providers` when `capacity_providers` is set |
| `community.aws.ecs_service` | `aws_ecs_service` |
| `community.aws.ecs_taskdefinition` | `aws_ecs_task_definition` |
| `community.aws.application_autoscaling_policy` | `aws_appautoscaling_policy`, plus the `aws_appautoscaling_target` with `minimum_tasks` and `maximum_tasks` |
| `azure.azcollection.azure_rm_resourcegroup` | `azurerm_resource_group` |
| `azure.azcollection.azure_rm_virtualnetwork` | `azurerm_virtual_network` |
| `azure.azcollection.azure_rm_subnet` | `azurerm_subnet` |
| `azure.azcollection.azure_rm_securitygroup` | `azurerm_network_security_group` |
| `azure.azcollection.azure_rm_publicipaddress` | `azurerm_public_ip` |
| `azure.azcollection.azure_rm_virtualmachine` | `azurerm_linux_virtual_machine`, or `azurerm_windows_virtual_machine` when `os_type` is `Windows`; plus one `azurerm_managed_disk` per new data disk, and the `azurerm_public_ip` the module makes when it is given no network interface |
| `azure.azcollection.azure_rm_storageaccount` | `azurerm_storage_account` |
| `azure.azcollection.azure_rm_mysqlflexibleserver` | `azurerm_mysql_flexible_server` |
| `azure.azcollection.azure_rm_postgresqlflexibleserver` | `azurerm_postgresql_flexible_server` |
| `azure.azcollection.azure_rm_loadbalancer` | `azurerm_lb` |
| `azure.azcollection.azure_rm_virtualmachinescaleset` | `azurerm_linux_virtual_machine_scale_set`, or `azurerm_windows_virtual_machine_scale_set` when `os_type` is `Windows` |
| `azure.azcollection.azure_rm_autoscale` | `azurerm_monitor_autoscale_setting` |
| `azure.azcollection.azure_rm_aks` | `azurerm_kubernetes_cluster`, plus one `azurerm_kubernetes_cluster_node_pool` per pool after the first system pool |
| `azure.azcollection.azure_rm_aksagentpool` | `azurerm_kubernetes_cluster_node_pool` |
| `azure.azcollection.azure_rm_containerapp` | `azurerm_container_app` with its scale rules |
| `azure.azcollection.azure_rm_appgateway` | `azurerm_application_gateway` |
| `google.cloud.gcp_compute_network` | `google_compute_network` |
| `google.cloud.gcp_compute_subnetwork` | `google_compute_subnetwork` |
| `google.cloud.gcp_compute_address` | `google_compute_address` |
| `google.cloud.gcp_compute_instance` | `google_compute_instance`, plus one `google_compute_disk` per new disk next to the boot disk |
| `google.cloud.gcp_compute_instance_template` | `google_compute_instance_template` |
| `google.cloud.gcp_compute_instance_group_manager` | `google_compute_instance_group_manager` |
| `google.cloud.gcp_compute_autoscaler` | `google_compute_autoscaler` |
| `google.cloud.gcp_compute_region_instance_group_manager` | `google_compute_region_instance_group_manager` |
| `google.cloud.gcp_compute_region_autoscaler` | `google_compute_region_autoscaler` |
| `google.cloud.gcp_sql_instance` | `google_sql_database_instance` |
| `google.cloud.gcp_storage_bucket` | `google_storage_bucket` |
| `google.cloud.gcp_container_cluster` | `google_container_cluster` |
| `google.cloud.gcp_container_node_pool` | `google_container_node_pool` |
| `google.cloud.gcp_cloudrunv2_service` | `google_cloud_run_v2_service` |
| `google.cloud.gcp_cloudrunv2_worker_pool` | `google_cloud_run_v2_worker_pool` |
| `google.cloud.gcp_vertexai_index_endpoint_deployed_index` | `google_vertex_ai_index_endpoint_deployed_index` |

The mapping files live in `stackweight/catalog/data/ansible`, one per collection, and link
each module to its documentation.

## How links are inferred

Terraform names the resources it depends on (`aws_subnet.a.id`). A playbook links resources
in two ways, and the parser follows both:

- **Registered results.** A task that reads another task's registered result, such as
  `vpc_subnet_id: "{{ private_a.subnet.id }}"` or
  `target_id: "{{ api.results[item].instance_ids[0] }}"`, gets a reference edge to the
  resource that task created, as `aws_subnet.private_a.id` would in Terraform. Loops keep
  their positions, so the second loop item links to the second instance. A result describes
  the resource the module manages, not the ones made from its arguments: a load balancer's
  `dns_name` links to the load balancer, not to its listeners.
- **Cloud names.** An argument that names a resource by its cloud name links to the task
  that creates a resource of that type and name: an RDS instance's `db_subnet_group_name`
  and a read replica's `source_db_instance_identifier`, a cache's `cache_subnet_group`, a
  listener's `TargetGroupName` in `DefaultActions`, a target registration's
  `target_group_name`, an Azure subnet's `virtual_network_name`.

A name that no task in the stack creates is reported with the warning
`ansible_reference_not_found`, for example a listener that forwards to a target group the
playbook never creates; nothing is linked behind it. Values that are already cloud ids or
ARNs (`subnet-0123456789abcdef0`, `arn:aws:...`) name existing resources outside the stack
and are not reported.

Placement follows the links: a resource in a subnet that the stack creates takes that
subnet's zone and network, and a resource in several subnets (a load balancer, a database
subnet group) records all of them and their zones, as the Terraform parser does. A load
balancer's subnet count then gives its zone nodes and public addresses.

## Same stack, same estimate

`packages/core/tests/fixtures/stacks/terraform/aws_test_stack` and
`.../ansible/aws_test_stack` hold one stack written both ways. A test parses both and
requires the same resources, links, placement, priced attributes and estimate (total, line
items and unpriced items) with the same prices. A gap there is fixed in the Ansible
mapping, not by loosening the test.

## Unknowns

A value that depends on something the playbooks do not contain (an undefined variable, a
vaulted file, a result only known after the run) is recorded as unknown with the reason. A
loop or count that cannot be evaluated gives one placeholder resource such as
`ansible.site.api_servers.aws_instance[*]`. A task whose `when` cannot be evaluated is kept and
priced, and its resource has `conditional: true`.

| Reason | What to do |
| --- | --- |
| `undefined variable: X` | Give `--extra-var X=...`, or define it in `group_vars` |
| `region not set in the task` | The region comes from your shell or your profile, which are not read. Set `region` in the task, or for all tasks in `module_defaults` under `group/aws`, as above |
| `data source requires live lookup: aws_ami` | Nothing: an image id changes no price |

## Warnings

Problems with the files do not stop the parse. The rest is still read. `estimate`, `evaluate`, `load`
and `compare` print those that leave something out, and all of them are in `warnings` of the parsed file:

```sh
jq -r '.warnings[] | "\(.code): \(.message)"' shop.json
```

| Warning | Meaning |
| --- | --- |
| `ansible_vault_file` | The file is encrypted. Give the values that decide size or number with `--extra-var` |
| `ansible_module_not_mapped` | A cloud module that this version cannot price |
| `ansible_reference_not_found` | An argument names a resource that no task creates |
| `ansible_role_missing`, `ansible_role_skipped` | A role is not in the directory, or its name is not known. Install it below the stack's `roles` folder |
| `ansible_import_skipped`, `ansible_tasks_missing` | A playbook or a task file with a templated name, or one that is missing. Nothing in it is counted |
| `ansible_play_key` | A play has something that Ansible does not know, such as `task` for `tasks`. What it holds is not counted |
| `ansible_task_skipped` | A task that could not be read |
| `ansible_vars_file_missing` | A `vars_files` or `include_vars` file was not found, or its name is not known |
| `ansible_yaml_error`, `ansible_file_unreadable`, `ansible_config_unreadable`, `ansible_inventory_line` | A file or a line could not be read. The message says where |
| `ansible_outside_stack` | The inventory or a playbook is outside the directory. Give the directory above it |

`parse` ends with exit code 1 and `no infrastructure code found` when the directory has no playbook. A
playbook is a YAML list whose entries have `hosts` or `import_playbook`.

## From Python

```python
from pathlib import Path

from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.base import ParseOptions

options = ParseOptions(extra_vars={"api_count": 2, "api_type": "t4g.small"})
stack = AnsibleParser().parse(Path("shop-ansible"), options)
for resource in stack.resources:
    print(resource.address, resource.type)
```

## Next

- [Estimate monthly cost](estimate.md): prices, usage figures and how to read the result.
- [Evaluate load and bottlenecks](load.md): what the stack holds, and what a spike does to it.
- [Command-line reference](../reference/cli.md#stackweight-parse): every option and exit code.
