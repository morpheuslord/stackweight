"""Cloud module mapping: types, counts, state, loops, conditions and configuration tasks."""

import re
from pathlib import Path
from typing import Any

import pytest

from stackweight.models.values import Origin, Source, Unknown
from stackweight.parsers.ansible.mapping_schema import CollectionMapping
from stackweight.parsers.ansible.models import Task
from stackweight.parsers.ansible.module_build import get_all
from stackweight.parsers.ansible.modules_map import (
    MAPPING_DIR,
    ModuleMapper,
    get_path,
    is_absent,
)
from stackweight.parsers.ansible.runner import TaskRunner
from stackweight.parsers.ansible.templating import TaskResult
from stackweight.yamlsafe import VaultValue, load_yaml

ORIGIN = Origin(file="site.yml", line=3)


@pytest.fixture(scope="module")
def mapper() -> ModuleMapper:
    return ModuleMapper.load_builtin()


@pytest.fixture
def runner(mapper: ModuleMapper) -> TaskRunner:
    return TaskRunner(mapper)


def task(module: str, args: dict[str, Any], **kw: Any) -> Task:
    return Task(module=module, args=args, origin=ORIGIN, **kw)


EC2 = "amazon.aws.ec2_instance"


def test_every_mapping_file_is_valid_and_cites_docs() -> None:
    files = sorted(MAPPING_DIR.glob("*.yaml"))
    assert [f.name for f in files] == [
        "amazon.aws.yaml",
        "azure.azcollection.yaml",
        "community.aws.yaml",
        "google.cloud.yaml",
    ]
    for path in files:
        mapping = CollectionMapping.model_validate(load_yaml(path.read_text()))
        for name, module in mapping.modules.items():
            assert name.startswith(mapping.collection + ".")
            assert module.docs.startswith("https://docs.ansible.com/")


def test_docs_list_every_mapped_module(mapper: ModuleMapper) -> None:
    docs = Path(__file__).parents[5] / "docs" / "getting-started" / "ansible.md"
    text = docs.read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `([a-z_]+\.[a-z_]+\.[a-z0-9_]+)` \|", text, re.MULTILINE))
    assert listed == mapper.known_modules


def test_plan_module_coverage(mapper: ModuleMapper) -> None:
    expected = {
        "amazon.aws": [
            "ec2_instance", "ec2_vpc_net", "ec2_vpc_subnet", "ec2_security_group",
            "ec2_vpc_nat_gateway", "ec2_vpc_igw", "elb_application_lb", "rds_instance",
            "s3_bucket", "lambda", "cloudwatchlogs_log_group", "ec2_eip",
        ],
        "azure.azcollection": [
            "azure_rm_virtualmachine", "azure_rm_virtualnetwork", "azure_rm_subnet",
            "azure_rm_securitygroup", "azure_rm_publicipaddress", "azure_rm_storageaccount",
            "azure_rm_postgresqlflexibleserver", "azure_rm_loadbalancer",
        ],
        "community.aws": [
            "elb_target_group", "elb_target", "elasticache", "cloudfront_distribution",
            "s3_lifecycle",
        ],
        "google.cloud": [
            "gcp_compute_instance", "gcp_compute_network", "gcp_compute_subnetwork",
            "gcp_compute_address", "gcp_sql_instance", "gcp_storage_bucket",
            "gcp_container_cluster", "gcp_container_node_pool",
        ],
    }  # fmt: skip
    for collection, modules in expected.items():
        for module in modules:
            assert mapper.mapping(f"{collection}.{module}") is not None, module


def test_ec2_instance_maps_to_aws_instance(runner: TaskRunner) -> None:
    t = task(
        EC2,
        {
            "name": "api",
            "instance_type": "{{ size }}",
            "image_id": "ami-123",
            "vpc_subnet_id": "subnet-1",
            "security_groups": ["api-sg"],
            "region": "eu-west-1",
            "availability_zone": "eu-west-1a",
            "volumes": [{"device_name": "/dev/xvda", "ebs": {"volume_size": 30}}],
        },
    )
    out = runner.run(t, {"size": "t3.medium"}, address_prefix="ansible.site.api", name="api")
    assert out.kind == "resource"
    [res] = out.resources
    assert (res.address, res.type, res.provider, res.name) == (
        "ansible.site.api.aws_instance",
        "aws_instance",
        "aws",
        "api",
    )
    attrs = res.attributes
    assert attrs["instance_type"].value == "t3.medium"
    assert attrs["instance_type"].source is Source.VARIABLE
    assert attrs["ami"].value == "ami-123" and attrs["ami"].source is Source.CODE
    assert attrs["root_block_device"].value == [{"volume_size": 30}]
    assert attrs["vpc_security_group_ids"].value == ["api-sg"]
    assert attrs["tags"].value == {"Name": "api"}  # the module's name is the Name tag
    assert res.placement.region.value == "eu-west-1"
    assert res.placement.zone.value == "eu-west-1a"
    assert res.placement.subnet_id.value == "subnet-1"
    assert res.source_ref == ORIGIN
    assert out.names == {"ansible.site.api.aws_instance": "api"}
    assert {(r.attribute, r.type) for r in out.references} == {
        ("subnet_id", "aws_subnet"),
        ("vpc_security_group_ids", "aws_security_group"),
    }


def test_exact_count_creates_n_resources(runner: TaskRunner) -> None:
    t = task(EC2, {"name": "w", "exact_count": "{{ n }}", "instance_type": "t3.micro"})
    out = runner.run(t, {"n": "3"}, address_prefix="ansible.site.w", name="w")
    assert [r.address for r in out.resources] == [
        "ansible.site.w.aws_instance[0]",
        "ansible.site.w.aws_instance[1]",
        "ansible.site.w.aws_instance[2]",
    ]
    zero = runner.run(task(EC2, {"exact_count": 0}), {})
    assert zero.resources == []


def test_unknown_count_yields_placeholder(runner: TaskRunner) -> None:
    out = runner.run(task(EC2, {"exact_count": "{{ n }}"}), {}, address_prefix="ansible.p.t")
    [res] = out.resources
    assert res.address == "ansible.p.t.aws_instance[*]"
    [record] = out.unknowns
    assert record.attribute == "count" and record.fillable
    assert record.variable == "n" and record.depends_on_vars == ["n"]
    out = runner.run(task(EC2, {"count": "many"}), {})
    assert out.unknowns[0].reason == "count is not a whole number"
    out = runner.run(task(EC2, {"count": 10**6}), {})
    assert out.unknowns[0].reason == "count above the limit of 10000"


def test_state_absent_skipped(runner: TaskRunner) -> None:
    out = runner.run(task(EC2, {"name": "x", "state": "absent"}), {})
    assert out.resources == [] and out.kind == "skipped"
    out = runner.run(task(EC2, {"name": "x", "state": "{{ s }}"}), {})
    [res] = out.resources
    assert res.conditional


def test_loop_creates_one_resource_per_item(runner: TaskRunner) -> None:
    subnet = "amazon.aws.ec2_vpc_subnet"
    t = task(
        subnet,
        {"cidr": "{{ item.cidr }}", "az": "{{ item.az }}", "vpc_id": "vpc-1"},
        loop="{{ subnets }}",
        loop_kind="loop",
    )
    subnets = [{"cidr": "10.0.1.0/24", "az": "eu-west-1a"}, {"cidr": "10.0.2.0/24", "az": "b"}]
    out = runner.run(t, {"subnets": subnets}, address_prefix="ansible.net.subnets")
    assert [r.address for r in out.resources] == [
        "ansible.net.subnets.aws_subnet[0]",
        "ansible.net.subnets.aws_subnet[1]",
    ]
    first, second = out.resources
    assert first.attributes["cidr_block"].value == "10.0.1.0/24"
    assert first.placement.region.value == "eu-west-1"
    assert second.placement.region.reason == "region not set in the task"


@pytest.mark.parametrize(
    ("kind", "loop", "expected"),
    [
        ("items", [["a", "b"], "c"], ["a", "b", "c"]),
        ("list", "{{ names }}", ["x", "y"]),
        ("items", "solo", ["solo"]),
        ("dict", {"k1": "a", "k2": "b"}, ["a", "b"]),
        ("together", [["a", "b"], ["c"]], ["a", "b"]),
        ("indexed_items", ["a"], ["a"]),
    ],
)
def test_loop_kinds(runner: TaskRunner, kind: str, loop: object, expected: list[str]) -> None:
    value = {
        "items": "{{ item }}",
        "list": "{{ item }}",
        "dict": "{{ item.value }}",
        "together": "{{ item[0] }}",
        "indexed_items": "{{ item[1] }}",
    }[kind]
    t = task("amazon.aws.s3_bucket", {"name": value}, loop=loop, loop_kind=kind)
    out = runner.run(t, {"names": ["x", "y"]}, address_prefix="ansible.s.b")
    assert [r.attributes["bucket"].value for r in out.resources] == expected
    if kind == "dict":
        assert out.resources[0].address == 'ansible.s.b.aws_s3_bucket["k1"]'


@pytest.mark.parametrize(
    ("kind", "loop", "reason"),
    [
        ("loop", "{{ missing }}", "undefined variable: missing"),
        ("fileglob", "*.txt", "lookup not evaluated: fileglob"),
        ("dict", ["a"], "with_dict needs a mapping"),
        ("together", ["a"], "with_together needs a list of lists"),
        ("loop", "{{ 3 }}", "loop is not a list"),
        ("loop", "{{ range(10001) | list }}", "template blocked: range longer than 10000"),
    ],
)
def test_unknown_loop_gives_placeholder(
    runner: TaskRunner, kind: str, loop: object, reason: str
) -> None:
    t = task("amazon.aws.s3_bucket", {"name": "b-{{ item }}"}, loop=loop, loop_kind=kind)
    out = runner.run(t, {}, address_prefix="ansible.s.b")
    [res] = out.resources
    assert res.address == "ansible.s.b.aws_s3_bucket[*]"
    counts = [u for u in out.unknowns if u.attribute == "count"]
    assert [u.reason for u in counts] == [reason]


def test_loop_over_too_many_items(runner: TaskRunner) -> None:
    t = task("amazon.aws.s3_bucket", {"name": "b"}, loop=list(range(10_001)), loop_kind="loop")
    out = runner.run(t, {})
    assert out.unknowns[-1].reason == "loop longer than the limit of 10000"


def test_unevaluable_when_marks_conditional(runner: TaskRunner) -> None:
    t = task("amazon.aws.s3_bucket", {"name": "b"}, when=["create_bucket | bool"])
    out = runner.run(t, {})
    [res] = out.resources
    assert res.conditional
    t = task("amazon.aws.s3_bucket", {"name": "b"}, when=["{{ vault_flag }}"])
    assert runner.run(t, {"vault_flag": VaultValue()}).resources[0].conditional


def test_false_when_skips(runner: TaskRunner) -> None:
    t = task("amazon.aws.s3_bucket", {"name": "b"}, when=["env == 'prod'", True])
    assert runner.run(t, {"env": "dev"}).resources == []
    assert len(runner.run(t, {"env": "prod"}).resources) == 1
    assert runner.run(task("amazon.aws.s3_bucket", {}, when=[False]), {}).kind == "skipped"
    for text in ("no", "False", ""):
        t = task("amazon.aws.s3_bucket", {"name": "b"}, when=["{{ flag }}"])
        assert runner.run(t, {"flag": text}).resources == []
    t = task("amazon.aws.s3_bucket", {"name": "b"}, when=["{{ flag }}"])
    assert len(runner.run(t, {"flag": "maybe"}).resources) == 1
    t = task(
        "amazon.aws.s3_bucket",
        {"name": "{{ item }}"},
        loop=["a", "b"],
        loop_kind="loop",
        when=["item != 'a'"],
        register_as="buckets",
    )
    out = runner.run(t, {}, address_prefix="ansible.s.b")
    assert [r.address for r in out.resources] == ["ansible.s.b.aws_s3_bucket[1]"]
    assert isinstance(out.registered, dict) and isinstance(out.registered["results"], list)
    assert [r.reasons for r in out.registered["results"] if isinstance(r, TaskResult)] == [
        {"task skipped by its condition: task"},
        {"known after apply: ansible.s.b.aws_s3_bucket[1]"},
    ]


def test_non_cloud_module_counts_as_config_task(runner: TaskRunner) -> None:
    out = runner.run(task("ansible.builtin.apt", {"name": "nginx"}), {})
    assert out.kind == "config" and out.resources == [] and not out.unmapped
    out = runner.run(task("ansible.builtin.debug", {"msg": "x"}), {})
    assert out.kind == "control"
    out = runner.run(task("amazon.aws.ec2_key", {"name": "k"}), {})
    assert out.kind == "config" and not out.unmapped
    out = runner.run(task("community.aws.ecs_cluster", {"name": "k"}), {})
    assert out.kind == "config" and out.unmapped == 1
    out = runner.run(task("amazon.aws.ec2_vpc_net_info", {}), {})
    assert not out.unmapped


def test_set_fact_and_register(runner: TaskRunner) -> None:
    out = runner.run(
        task("ansible.builtin.set_fact", {"vpc_name": "{{ env }}-vpc", "cacheable": True}),
        {"env": "prod"},
    )
    assert out.facts == {"vpc_name": "prod-vpc"}
    t = task("amazon.aws.ec2_vpc_net", {"name": "v"}, register_as="vpc")
    out = runner.run(t, {}, address_prefix="ansible.s.vpc")
    assert isinstance(out.registered, Unknown)
    assert out.registered.reasons == {"known after apply: ansible.s.vpc.aws_vpc"}
    t = task("amazon.aws.ec2_ami_info", {"owners": ["amazon"]}, register_as="ami")
    out = runner.run(t, {}, address_prefix="ansible.s.ami")
    assert out.resources[0].mode == "data"
    assert isinstance(out.registered, Unknown)
    assert out.registered.reasons == {"data source requires live lookup: aws_ami"}
    t = task("ansible.builtin.command", {"_raw_params": "x"}, register_as="cmd")
    ran = runner.run(t, {}, name="run").registered
    assert isinstance(ran, Unknown) and ran.reasons == {"runtime result of task: run"}
    assert runner.run(t, {}, name="run").registered.reasons == {"runtime result of task: run"}
    t = task("amazon.aws.s3_bucket", {"name": "b", "state": "absent"}, register_as="b")
    gone = runner.run(t, {}).registered
    assert isinstance(gone, Unknown) and gone.reasons == {"resource not created: state is absent"}
    t = task("amazon.aws.s3_bucket", {"name": "b"}, when=[False], register_as="b")
    skipped = runner.run(t, {}).registered
    assert isinstance(skipped, Unknown)
    assert skipped.reasons == {"task skipped by its condition: task"}


def test_module_defaults_and_omit(runner: TaskRunner) -> None:
    t = task(
        "amazon.aws.s3_bucket",
        {"tags": "{{ missing | default(omit) }}"},
        module_defaults={"group/aws": {"region": "eu-west-1"}, "s3_bucket": {"name": "dflt"}},
    )
    [res] = runner.run(t, {}).resources
    assert res.placement.region.value == "eu-west-1"
    assert res.attributes["bucket"].value == "dflt"
    assert "tags" not in res.attributes


def test_children_from_list_arguments(runner: TaskRunner) -> None:
    t = task(
        "amazon.aws.elb_application_lb",
        {
            "name": "alb",
            "listeners": [{"Protocol": "HTTP", "Port": 80, "DefaultActions": []}],
            "region": "eu-west-1",
        },
    )
    out = runner.run(t, {}, address_prefix="ansible.s.alb", name="alb")
    lb, listener = out.resources
    assert lb.type == "aws_lb" and lb.attributes["load_balancer_type"].value == "application"
    assert lb.attributes["load_balancer_type"].source is Source.DEFAULT
    assert lb.attributes["internal"].value is False
    assert listener.address == "ansible.s.alb.aws_lb_listener[0]"
    assert listener.attributes["port"].value == 80
    assert (
        listener.attributes["load_balancer_arn"].reason == "known after apply: ansible.s.alb.aws_lb"
    )
    assert listener.placement.region.value == "eu-west-1"
    t = task("amazon.aws.ec2_vpc_route_table", {"vpc_id": "v", "subnets": "{{ subs }}"})
    out = runner.run(t, {}, address_prefix="ansible.s.rt")
    assert [r.address for r in out.resources] == [
        "ansible.s.rt.aws_route_table",
        "ansible.s.rt.aws_route_table_association[*]",
    ]
    assert out.unknowns[-1].attribute == "count"
    t = task("amazon.aws.ec2_vpc_route_table", {"vpc_id": "v", "subnets": ["subnet-a"]})
    out = runner.run(t, {}, address_prefix="ansible.s.rt")
    assoc = out.resources[1]
    assert assoc.attributes["subnet_id"].value == "subnet-a"
    assert assoc.placement.subnet_id.value == "subnet-a"
    assert out.references[-1].values == ["subnet-a"]


def test_children_from_a_shape_or_a_template(runner: TaskRunner) -> None:
    pools = [
        {"name": "web", "count": 3, "vm_size": "Standard_D4s_v5"},
        {"name": "more", "count": 1},
    ]
    t = task("azure.azcollection.azure_rm_aks", {"name": "k", "agent_pool_profiles": pools})
    cluster, more = runner.run(t, {}, address_prefix="ansible.s.k").resources
    assert cluster.attributes["default_node_pool"].value == [
        {"name": "web", "node_count": 3, "vm_size": "Standard_D4s_v5"}
    ]
    assert more.attributes["node_count"].value == 1
    t = task("azure.azcollection.azure_rm_aks", {"name": "k", "agent_pool_profiles": "{{ later }}"})
    out = runner.run(t, {}, address_prefix="ansible.s.k")
    assert out.resources[1].address == "ansible.s.k.azurerm_kubernetes_cluster_node_pool[*]"
    assert out.unknowns[-1].attribute == "count" and out.unknowns[-1].variable == "later"
    scaled = {"policy_name": "p", "resource_id": "table/t", "minimum_tasks": 1, "maximum_tasks": 5}
    policy = "community.aws.application_autoscaling_policy"
    out = runner.run(task(policy, scaled), {}, address_prefix="ansible.s.p")
    assert out.resources[1].attributes["max_capacity"].value == 5
    second = {"policy_name": "q", "resource_id": "table/t"}  # the target is there already
    out = runner.run(task(policy, second), {}, address_prefix="ansible.s.q")
    assert [r.type for r in out.resources] == ["aws_appautoscaling_policy"]


def test_a_pool_of_google_that_does_not_scale(runner: TaskRunner) -> None:
    bounds = {"min_node_count": 1, "max_node_count": 9}
    module = "google.cloud.gcp_container_node_pool"
    for enabled, scales in ((True, True), (False, False)):
        args = {"name": "p", "autoscaling": {"enabled": enabled, **bounds}}
        out = runner.run(task(module, args), {}, address_prefix="ansible.s.p")
        assert ("autoscaling" in out.resources[0].attributes) is scales


def test_type_choice_and_zone_to_region(runner: TaskRunner) -> None:
    vm = "azure.azcollection.azure_rm_virtualmachine"
    out = runner.run(task(vm, {"name": "w", "os_type": "Windows", "location": "westeurope"}), {})
    assert out.resources[0].type == "azurerm_windows_virtual_machine"
    out = runner.run(task(vm, {"name": "l", "zones": ["2"]}), {})
    res = out.resources[0]
    assert res.type == "azurerm_linux_virtual_machine"
    assert res.attributes["zone"].value == "2"
    gke = "google.cloud.gcp_container_cluster"
    zonal = runner.run(task(gke, {"name": "c", "location": "europe-west1-b"}), {}).resources[0]
    assert (zonal.placement.region.value, zonal.placement.zone.value) == (
        "europe-west1",
        "europe-west1-b",
    )
    regional = runner.run(task(gke, {"name": "c", "location": "europe-west1"}), {}).resources[0]
    assert regional.placement.region.value == "europe-west1"
    assert regional.placement.zone.is_unknown


def test_unknown_attributes_are_recorded(runner: TaskRunner) -> None:
    t = task(
        "amazon.aws.rds_instance",
        {
            "id": "db",
            "db_instance_class": "{{ db_class }}",
            "master_username": "{{ vault_user }}",
            "vpc_security_group_ids": ["{{ sg.group_id }}"],
        },
    )
    variables = {
        "vault_user": VaultValue(),
        "sg": Unknown.of("known after apply: ansible.s.sg.aws_security_group"),
    }
    out = runner.run(t, variables, address_prefix="ansible.s.db")
    records = {u.attribute: u for u in out.unknowns}
    assert set(records) == {"instance_class", "username"}
    assert records["instance_class"].fillable and records["instance_class"].variable == "db_class"
    assert not records["username"].fillable
    attrs = out.resources[0].attributes
    assert attrs["vpc_security_group_ids"].value == ["${ansible.s.sg.aws_security_group.id}"]
    assert attrs["vpc_security_group_ids"].reason == (
        "known after apply: ansible.s.sg.aws_security_group"
    )


def test_get_path() -> None:
    data = {"a": {"b": [1, {"c": 2}]}, "u": Unknown.of("x")}
    assert get_path(data, "a.b.1.c") == 2
    assert is_absent(get_path(data, "a.z"))
    assert is_absent(get_path(data, "a.b.5"))
    assert get_path(data, "u.v") == Unknown.of("x")


def test_get_all() -> None:
    data = {"a": [{"b": 1}, {"c": 2}, {"b": [3]}], "n": 4}
    assert get_all(data, "a.*.b") == [1, [3]]
    assert get_all(data, "a.*") == data["a"]
    assert get_all({"x": [{"y": [{"z": 1}, {"z": 2}]}]}, "x.*.y.*.z") == [1, 2]
    assert get_all(data, "n.*.b") == []
    assert get_all([{"b": 5}], "*.b") == [5]


def test_ec2_instance_tags_keep_their_own_name(runner: TaskRunner) -> None:
    t = task(EC2, {"name": "api", "instance_type": "t3.micro", "tags": {"Name": "x", "Env": "p"}})
    [res] = runner.run(t, {}, address_prefix="ansible.s.api", name="api").resources
    assert res.attributes["tags"].value == {"Name": "x", "Env": "p"}
    [bare] = runner.run(task(EC2, {"instance_type": "t3.micro"}), {}).resources
    assert "tags" not in bare.attributes


def test_listener_names_its_target_group(runner: TaskRunner) -> None:
    t = task(
        "amazon.aws.elb_application_lb",
        {
            "name": "edge",
            "subnets": ["subnet-a", "subnet-b"],
            "listeners": [
                {
                    "Protocol": "HTTP",
                    "Port": 80,
                    "DefaultActions": [{"Type": "forward", "TargetGroupName": "web"}],
                }
            ],
        },
    )
    out = runner.run(t, {}, address_prefix="ansible.s.lb", name="lb")
    lb, listener = out.resources
    assert lb.placement.subnet_id.value == ["subnet-a", "subnet-b"]
    assert listener.type == "aws_lb_listener"
    assert [(r.source, r.attribute, r.type, r.values) for r in out.references] == [
        ("ansible.s.lb.aws_lb", "subnets", "aws_subnet", ["subnet-a", "subnet-b"]),
        ("ansible.s.lb.aws_lb_listener[0]", "default_action", "aws_lb_target_group", ["web"]),
    ]


def test_elb_target_registers_one_target(runner: TaskRunner) -> None:
    t = task(
        "community.aws.elb_target",
        {"target_group_name": "web", "target_id": "i-0abc", "target_port": 8080},
    )
    out = runner.run(t, {}, address_prefix="ansible.s.reg", name="reg")
    [res] = out.resources
    assert res.type == "aws_lb_target_group_attachment"
    assert res.attributes["target_id"].value == "i-0abc"
    assert res.attributes["port"].value == 8080
    assert [(r.attribute, r.type, r.values) for r in out.references] == [
        ("target_group_arn", "aws_lb_target_group", ["web"])
    ]
    gone = task("community.aws.elb_target", {"target_id": "i-0abc", "state": "absent"})
    assert runner.run(gone, {}).resources == []


def test_elasticache_uses_the_module_defaults(runner: TaskRunner) -> None:
    t = task("community.aws.elasticache", {"name": "cache", "state": "present"})
    [res] = runner.run(t, {}, address_prefix="ansible.s.c", name="c").resources
    values = {k: v.value for k, v in res.attributes.items()}
    assert values == {
        "cluster_id": "cache",
        "engine": "memcached",
        "node_type": "cache.t2.small",
        "num_cache_nodes": 1,
    }
    redis = task(
        "community.aws.elasticache",
        {"name": "c", "engine": "redis", "node_type": "cache.t3.micro", "num_nodes": 2},
    )
    [res] = runner.run(redis, {}).resources
    assert res.attributes["num_cache_nodes"].value == 2
    assert res.attributes["engine"].value == "redis"


def test_load_dir(tmp_path: Path) -> None:
    (tmp_path / "x.yaml").write_text(
        "collection: acme.cloud\nprovider: aws\ndocs: https://docs.ansible.com/x\n"
        "modules:\n  acme.cloud.box:\n"
        "    docs: https://docs.ansible.com/y\n    type: aws_instance\n"
    )
    mapper = ModuleMapper.load_dir(tmp_path)
    assert mapper.known_modules == {"acme.cloud.box"}
    assert mapper.defaults_groups("acme.cloud.box") == ["group/acme.cloud"]
