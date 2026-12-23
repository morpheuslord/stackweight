# Parse an Ansible stack

The Ansible parser reads playbooks, roles, inventories and variable files and works out
which cloud resources the tasks create. It never runs `ansible-playbook` and never calls a
cloud API. Each mapped module becomes the same canonical resource type the Terraform parser
uses (`amazon.aws.ec2_instance` becomes `aws_instance`), so an Ansible stack is priced, sized
and drawn by the same catalog as a Terraform one.

```sh
stackweight parse ./playbooks --out parsed.json
stackweight estimate ./playbooks --prices aws.jsonl.gz
```

```python
from pathlib import Path

from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.base import ParseOptions

stack = AnsibleParser().parse(Path("./playbooks"), ParseOptions(extra_vars={"env": "prod"}))
for resource in stack.resources:
    print(resource.address, resource.type)
```

Addresses read `ansible.<playbook>.<task name>.<type>`, with the loop index or count
position in brackets: the task `API instances` in `site.yml` looping three times gives
`ansible.site.api_instances.aws_instance[0]` to `[2]`. Playbooks pulled in with
`import_playbook` keep the importing playbook's name.

## What the parser supports

- Variables with Ansible's precedence: role defaults, inventory and `group_vars` /
  `host_vars`, play `vars` and `vars_files`, `include_vars`, `set_fact`, role parameters,
  block and task vars, then extra vars.
- Jinja templates and filters in a sandbox, `loop` and `with_items`, `with_list`,
  `with_dict` and `with_together`, `when`, `register`, `module_defaults` (including
  `group/aws`), roles, `include_role` and `import_role`, and `import_tasks` and
  `include_tasks` with a plain file name.
- Files encrypted with Ansible Vault are not read; values that depend on them stay unknown.

## Modules covered

Tasks of other modules are configuration tasks: they are counted, not priced. A module of a
covered collection that has no mapping is reported with the warning
`ansible_module_not_mapped`.

| Module | Resource type |
| --- | --- |
| `amazon.aws.ec2_instance` | `aws_instance` (`exact_count` or `count` gives one per instance; the first volume is the root volume; `name` is the `Name` tag) |
| `amazon.aws.ec2_vpc_net` | `aws_vpc` |
| `amazon.aws.ec2_vpc_subnet` | `aws_subnet` |
| `amazon.aws.ec2_vpc_igw` | `aws_internet_gateway` |
| `amazon.aws.ec2_eip` | `aws_eip` |
| `amazon.aws.ec2_vpc_nat_gateway` | `aws_nat_gateway` |
| `amazon.aws.ec2_vpc_route_table` | `aws_route_table`, plus one `aws_route_table_association` per subnet |
| `amazon.aws.ec2_security_group` | `aws_security_group` |
| `amazon.aws.elb_application_lb` | `aws_lb`, plus one `aws_lb_listener` per listener (a listener has no zone or subnet of its own) |
| `amazon.aws.rds_instance` | `aws_db_instance` (`source_db_instance_identifier` makes a read replica of that instance) |
| `amazon.aws.rds_subnet_group` | `aws_db_subnet_group` |
| `amazon.aws.s3_bucket` | `aws_s3_bucket` |
| `amazon.aws.lambda` | `aws_lambda_function` |
| `amazon.aws.cloudwatchlogs_log_group` | `aws_cloudwatch_log_group` |
| `amazon.aws.ec2_ami_info` | `aws_ami` (data source) |
| `community.aws.elb_target_group` | `aws_lb_target_group`, plus one `aws_lb_target_group_attachment` per entry of `targets` |
| `community.aws.elb_target` | `aws_lb_target_group_attachment` |
| `community.aws.elasticache` | `aws_elasticache_cluster` (the module's defaults apply: `memcached`, `cache.t2.small`, one node) |
| `community.aws.elasticache_subnet_group` | `aws_elasticache_subnet_group` |
| `community.aws.cloudfront_distribution` | `aws_cloudfront_distribution` (an origin whose `domain_name` reads a registered result links to that resource) |
| `community.aws.s3_lifecycle` | `aws_s3_bucket_lifecycle_configuration` |
| `community.aws.sqs_queue` | `aws_sqs_queue` (`queue_type: fifo` is a FIFO queue) |
| `azure.azcollection.azure_rm_resourcegroup` | `azurerm_resource_group` |
| `azure.azcollection.azure_rm_virtualnetwork` | `azurerm_virtual_network` |
| `azure.azcollection.azure_rm_subnet` | `azurerm_subnet` |
| `azure.azcollection.azure_rm_securitygroup` | `azurerm_network_security_group` |
| `azure.azcollection.azure_rm_publicipaddress` | `azurerm_public_ip` |
| `azure.azcollection.azure_rm_virtualmachine` | `azurerm_linux_virtual_machine`, or `azurerm_windows_virtual_machine` when `os_type` is `Windows` |
| `azure.azcollection.azure_rm_storageaccount` | `azurerm_storage_account` |
| `azure.azcollection.azure_rm_postgresqlflexibleserver` | `azurerm_postgresql_flexible_server` |
| `azure.azcollection.azure_rm_loadbalancer` | `azurerm_lb` |
| `google.cloud.gcp_compute_network` | `google_compute_network` |
| `google.cloud.gcp_compute_subnetwork` | `google_compute_subnetwork` |
| `google.cloud.gcp_compute_address` | `google_compute_address` |
| `google.cloud.gcp_compute_instance` | `google_compute_instance` |
| `google.cloud.gcp_sql_instance` | `google_sql_database_instance` |
| `google.cloud.gcp_storage_bucket` | `google_storage_bucket` |
| `google.cloud.gcp_container_cluster` | `google_container_cluster` |
| `google.cloud.gcp_container_node_pool` | `google_container_node_pool` |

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
`ansible.site.api.aws_instance[*]`. Pass missing values with `--extra-var key=value`.
