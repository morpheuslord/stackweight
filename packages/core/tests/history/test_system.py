"""One system out of several deployments: names, links, overlaps, copies."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from textwrap import dedent

import pytest
from support.fixture_snapshot import PHOTO_SHOP
from support.history import GIVEN_ONLY, assert_adds_up, shop_evaluator, version

from stackweight.catalog.loader import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.history.explain import explain, resource_history
from stackweight.history.links import find_links
from stackweight.history.system import (
    BOTH,
    Part,
    SystemSettings,
    aliases,
    arrange,
    assemble,
    copies,
    copy_stack,
    live_stack,
    short_names,
    suggest_copies,
    with_roots,
)
from stackweight.kubernetes.pools import Cluster, find_clusters
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

AT = datetime(2026, 12, 25, tzinfo=UTC)

BASE = """
terraform {
  backend "s3" {
    bucket = "shop-state"
    key    = "infra.tfstate"
  }
}
provider "aws" { region = "ap-south-1" }
resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
  tags = { Name = "shop-vpc" }
}
resource "aws_subnet" "a" {
  vpc_id            = aws_vpc.main.id
  availability_zone = "ap-south-1a"
}
resource "aws_sqs_queue" "events" { name = "shop-events" }
resource "aws_s3_bucket" "media" { bucket = "shop-media" }
resource "aws_dynamodb_table" "orders" {
  name         = "shop-orders"
  billing_mode = "PAY_PER_REQUEST"
}
resource "aws_lb" "public" { name = "shop-public" }
resource "aws_route53_record" "api" {
  zone_id = "Z1"
  name    = "api.shop.example"
  type    = "A"
  alias {
    name    = aws_lb.public.dns_name
    zone_id = aws_lb.public.zone_id
    evaluate_target_health = true
  }
}
output "subnet_id" { value = aws_subnet.a.id }
output "size" { value = "t3.large" }
"""


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(text), encoding="utf-8")
    return root


def parse(root: Path, files: dict[str, str]) -> ParsedStack:
    return parse_stack(write(root, files), ParseOptions())


def linked(stack: ParsedStack) -> set[tuple[str, str, str]]:
    return {(link.source, link.target, link.reason) for link in stack.links}


# -- names -------------------------------------------------------------------------------------


def test_a_single_root_is_one_deployment(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"main.tf": BASE})
    (base,) = stack.deployments
    assert (base.name, base.root, base.framework) == ("base", ".", "terraform")
    assert base.providers == ["aws"]
    assert base.role == "live"
    assert {r.deployment for r in stack.resources} == {None}


def test_the_largest_root_is_the_base_and_the_others_have_short_names(tmp_path: Path) -> None:
    queue = 'provider "aws" { region = "ap-south-1" }\nresource "aws_sqs_queue" "%s" {}\n'
    stack = parse(
        tmp_path,
        {
            "infra/main.tf": BASE,
            "aws/reports/main.tf": queue % "q",
            "old/reports/main.tf": queue % "q",
            "deploy/site.yml": """
                - hosts: localhost
                  tasks:
                    - name: Bucket
                      amazon.aws.s3_bucket: {name: shop-logs, region: ap-south-1}
                """,
        },
    )
    assert [(d.name, d.root, d.framework) for d in stack.deployments] == [
        ("base", "infra", "terraform"),
        ("reports", "aws/reports", "terraform"),
        ("deploy", "deploy", "ansible"),
        ("old-reports", "old/reports", "terraform"),
    ]
    assert {r.deployment for r in stack.resources if r.address.startswith("ansible.")} == {"deploy"}


def test_settings_name_and_order_deployments(tmp_path: Path) -> None:
    files = {
        "a/main.tf": BASE,
        "b/main.tf": 'provider "aws" { region = "ap-south-1" }\nresource "aws_eip" "x" {}\n',
    }
    stack = parse(tmp_path, files)
    named = assemble(
        [Part(None, "a", _root(stack, "a")), Part(None, "b", _root(stack, "b"))],
        SystemSettings(names={"a": "shop", "b": "base"}, order=["shop", "base"]),
        lambda: AT,
    )
    assert [d.name for d in named.deployments] == ["shop", "base"]
    assert named.created_at == AT


def _root(stack: ParsedStack, name: str) -> ParsedStack:
    from stackweight.history.system import deployment_stack, unprefixed

    found = next(d for d in stack.deployments if d.root == name)
    return unprefixed(deployment_stack(stack, found.name), found)


def test_a_system_needs_a_deployment() -> None:
    with pytest.raises(ValueError, match="at least one"):
        assemble([], SystemSettings(), lambda: AT)


# -- links -------------------------------------------------------------------------------------

PHOTOS = """
provider "aws" { region = "ap-south-1" }
data "terraform_remote_state" "infra" {
  backend = "s3"
  config  = { bucket = "shop-state", key = "infra.tfstate", region = "ap-south-1" }
}
data "aws_vpc" "main" { tags = { Name = "shop-vpc" } }
data "aws_s3_bucket" "media" { bucket = "shop-media" }
resource "aws_instance" "resize" {
  ami           = "ami-1"
  subnet_id     = data.terraform_remote_state.infra.outputs.subnet_id
  instance_type = data.terraform_remote_state.infra.outputs.size
}
resource "aws_security_group" "resize" { vpc_id = data.aws_vpc.main.id }
resource "aws_s3_bucket_notification" "n" { bucket = data.aws_s3_bucket.media.id }
resource "aws_lambda_function" "thumbs" {
  function_name = "shop-thumbs"
  memory_size   = 512
  environment {
    variables = {
      QUEUE_URL  = "https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events"
      TABLE_NAME = "shop-orders"
      API        = "https://api.shop.example/v1"
      MODE       = "shop-media"
    }
  }
}
"""


def test_links_between_two_terraform_roots(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"infra/main.tf": BASE, "photos/main.tf": PHOTOS})
    found = linked(stack)
    for link in (
        ("photos:aws_instance.resize", "infra:aws_subnet.a", "reads the output subnet_id"),
        (
            "photos:aws_security_group.resize",
            "infra:aws_vpc.main",
            "both have the tag Name shop-vpc",
        ),
        (
            "photos:aws_s3_bucket_notification.n",
            "infra:aws_s3_bucket.media",
            "both name the bucket shop-media",
        ),
        (
            "photos:aws_lambda_function.thumbs",
            "infra:aws_sqs_queue.events",
            "names the queue shop-events",
        ),
        (
            "photos:aws_lambda_function.thumbs",
            "infra:aws_dynamodb_table.orders",
            "names the table shop-orders",
        ),
        ("photos:aws_lambda_function.thumbs", "infra:aws_lb.public", "calls api.shop.example"),
    ):
        assert link in found
    # A setting called MODE that happens to hold a bucket's name is no use of the bucket.
    assert ("photos:aws_lambda_function.thumbs", "infra:aws_s3_bucket.media") not in {
        (a, b) for a, b, _ in found
    }


def test_an_output_with_a_known_value_is_that_value(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"infra/main.tf": BASE, "photos/main.tf": PHOTOS})
    instance = stack.resource("photos:aws_instance.resize")
    assert instance.attributes["instance_type"].value == "t3.large"
    assert not instance.attributes["instance_type"].is_unknown
    assert not any(
        u.address == instance.address and u.attribute == "instance_type" for u in stack.unknowns
    )


def test_a_link_places_a_resource_like_a_reference_does(tmp_path: Path) -> None:
    from support.history import catalog

    from stackweight.graph.build import build_graph

    stack = parse(tmp_path, {"infra/main.tf": BASE, "photos/main.tf": PHOTOS})
    assert build_graph(stack, catalog()).zone_of("photos:aws_instance.resize") == "ap-south-1a"


def test_a_state_kept_elsewhere_is_no_link(tmp_path: Path) -> None:
    other = PHOTOS.replace("infra.tfstate", "billing.tfstate")
    stack = parse(tmp_path, {"infra/main.tf": BASE, "photos/main.tf": other})
    assert not any("output" in reason for _, _, reason in linked(stack))


def test_an_open_backend_is_matched_by_the_output_only_one_root_has(tmp_path: Path) -> None:
    partial = BASE.replace('bucket = "shop-state"', "").replace('key    = "infra.tfstate"', "")
    stack = parse(tmp_path, {"infra/main.tf": partial, "photos/main.tf": PHOTOS})
    assert ("photos:aws_instance.resize", "infra:aws_subnet.a", "reads the output subnet_id") in (
        linked(stack)
    )


def test_links_cross_clouds(tmp_path: Path) -> None:
    azure = """
    provider "azurerm" {
      features {}
    }
    resource "azurerm_storage_account" "small" {
      name                     = "shopthumbs"
      resource_group_name      = "photos"
      location                 = "centralindia"
      account_tier             = "Standard"
      account_replication_type = "LRS"
    }
    resource "azurerm_linux_function_app" "resize" {
      name                = "shop-resize"
      resource_group_name = "photos"
      location            = "centralindia"
      service_plan_id     = "p"
      app_settings = {
        QUEUE = "https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events"
      }
      site_config {}
    }
    """
    reader = """
    resource "aws_ecs_task_definition" "feed" {
      family = "feed"
      container_definitions = jsonencode([{
        name = "feed", image = "x",
        environment = [{ name = "THUMBS", value = "https://shopthumbs.blob.core.windows.net/s" }]
      }])
    }
    """
    stack = parse(tmp_path, {"infra/main.tf": BASE + dedent(reader), "azure/photos/main.tf": azure})
    assert {(a, b) for a, b, _ in linked(stack)} == {
        ("azure/photos:azurerm_linux_function_app.resize", "infra:aws_sqs_queue.events"),
        ("infra:aws_ecs_task_definition.feed", "azure/photos:azurerm_storage_account.small"),
    }
    assert [d.providers for d in stack.deployments] == [["aws"], ["azure"]]


# -- overlaps ----------------------------------------------------------------------------------

REPORTS = """
provider "aws" { region = "ap-south-1" }
resource "aws_s3_bucket" "store" { bucket = "shop-media" }
resource "aws_sqs_queue" "jobs" {
  name                      = "shop-events"
  message_retention_seconds = 1209600
}
resource "aws_ecs_cluster" "main" { name = "main" }
"""


def test_a_parameter_hands_on_what_it_holds(tmp_path: Path) -> None:
    keeps = """
    resource "aws_ssm_parameter" "queue" {
      name  = "/shop/events-queue"
      type  = "String"
      value = aws_sqs_queue.events.arn
    }
    """
    reads = """
    provider "aws" { region = "ap-south-1" }
    data "aws_ssm_parameter" "queue" { name = "/shop/events-queue" }
    resource "aws_lambda_function" "resize" { function_name = "shop-resize" }
    resource "aws_lambda_event_source_mapping" "events" {
      event_source_arn = data.aws_ssm_parameter.queue.value
      function_name    = aws_lambda_function.resize.arn
    }
    """
    root = write(tmp_path, {"infra/main.tf": BASE + dedent(keeps), "photos/main.tf": reads})
    stack = parse_stack(root, ParseOptions())
    found = {(k.source, k.target): k.reason for k in stack.links}
    way = "photos:aws_lambda_event_source_mapping.events", "infra:aws_sqs_queue.events"
    assert found[way] == "reads it from the parameter /shop/events-queue"


def test_a_cluster_reaches_a_database_by_its_host_name(tmp_path: Path) -> None:
    """The settings are those the Kubernetes parser gives a service and a deployment."""
    database = """
    resource "aws_db_instance" "orders" { identifier = "shop-orders-db" }
    """
    stand_ins = """
    resource "aws_instance" "service" { ami = "x" }
    resource "aws_instance" "api" { ami = "x" }
    """
    root = write(tmp_path, {"infra/main.tf": BASE + dedent(database), "apps/main.tf": stand_ins})
    stack = parse_stack(root, ParseOptions())
    host = "shop-orders-db.c9akciq32rgw.ap-south-1.rds.amazonaws.com"
    env = [{"name": "EVENTS_QUEUE", "value": "shop-events"}]
    settings = {
        "apps:aws_instance.service": ("kubernetes_service", {"external_name": host}),
        "apps:aws_instance.api": ("kubernetes_deployment", {"container": [{"env": env}]}),
    }
    resources = []
    for resource in stack.resources:
        if resource.address in settings:
            kind, values = settings[resource.address]
            attributes = {k: AttrValue(value=v, source=Source.CODE) for k, v in values.items()}
            resource = resource.model_copy(update={"type": kind, "attributes": attributes})
        resources.append(resource)
    linked = find_links(stack.model_copy(update={"resources": resources}))
    assert {(k.source, k.target) for k in linked.links} == {
        ("apps:aws_instance.service", "infra:aws_db_instance.orders"),
        ("apps:aws_instance.api", "infra:aws_sqs_queue.events"),
    }


def test_the_same_thing_in_two_deployments_counts_once(tmp_path: Path) -> None:
    infra = BASE + 'resource "aws_ecs_cluster" "main" { name = "main" }\n'
    stack = parse(tmp_path, {"infra/main.tf": infra, "reports/main.tf": REPORTS})
    assert [(o.address, o.others, o.reason, o.decided) for o in stack.overlaps] == [
        (
            "infra:aws_s3_bucket.media",
            ["reports:aws_s3_bucket.store"],
            "both are the bucket shop-media",
            False,
        ),
        (
            "infra:aws_sqs_queue.events",
            ["reports:aws_sqs_queue.jobs"],
            "both are the queue shop-events",
            False,
        ),
    ]  # and not the two clusters: everybody calls theirs main
    live = live_stack(stack)
    assert "reports:aws_s3_bucket.store" not in {r.address for r in live.resources}
    assert live_stack(live) is live
    assert aliases(stack)["reports:aws_sqs_queue.jobs"] == "infra:aws_sqs_queue.events"


def test_a_person_decides_who_owns_an_overlap(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"infra/main.tf": BASE, "reports/main.tf": REPORTS})
    settings = SystemSettings(
        owners={
            "infra:aws_s3_bucket.media": "reports",
            "infra:aws_sqs_queue.events": BOTH,
        }
    )
    decided = arrange(stack, settings)
    (bucket,) = decided.overlaps
    assert bucket.address == "reports:aws_s3_bucket.store"
    assert bucket.others == ["infra:aws_s3_bucket.media"]
    assert bucket.decided
    assert arrange(decided, SystemSettings()).overlaps == stack.overlaps


def test_the_same_name_in_two_regions_or_accounts_is_two_things(tmp_path: Path) -> None:
    far = REPORTS.replace("ap-south-1", "eu-west-1")
    stack = parse(tmp_path, {"infra/main.tf": BASE, "reports/main.tf": far})
    assert [o.address for o in stack.overlaps] == ["infra:aws_s3_bucket.media"]
    role = (
        '\nresource "aws_lambda_function" "f" {{\n  function_name = "f{0}"\n'
        '  role = "arn:aws:iam::{0}:role/x"\n}}\n'
    )
    a, b = "111111111111", "222222222222"
    apart = parse(
        tmp_path / "two",
        {
            "infra/main.tf": BASE + role.format(a),
            "reports/main.tf": REPORTS + role.format(b),
        },
    )
    assert [o.address for o in apart.overlaps] == ["infra:aws_s3_bucket.media"]


def test_the_same_code_for_two_environments_does_not_overlap(tmp_path: Path) -> None:
    """One folder per environment, each in its own account: the names are the same by design."""
    shared = BASE.replace("shop-media", "shop-media-%s")
    stack = parse(
        tmp_path,
        {"envs/prod/main.tf": shared % "prod", "envs/staging/main.tf": shared % "staging"},
    )
    assert stack.overlaps == []


# -- copies ------------------------------------------------------------------------------------


def test_a_staging_folder_is_a_hint_and_changes_nothing(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"envs/prod/main.tf": BASE, "envs/staging/main.tf": BASE})
    assert [d.name for d in stack.deployments] == ["base", "staging"]
    assert [d.role for d in stack.deployments] == ["live", "live"]
    (hint,) = suggest_copies(stack)
    assert (hint.name, hint.copy_of) == ("staging", "base")
    assert "envs/staging" in hint.reason
    (warning,) = [w for w in stack.warnings if w.code == "deployment_looks_like_a_copy"]
    assert "counts as part of the live system" in warning.message


def test_a_copy_is_a_system_of_its_own(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"envs/prod/main.tf": BASE, "envs/staging/main.tf": BASE})
    marked = arrange(stack, SystemSettings(roles={"staging": "copy"}, copy_of={"staging": "base"}))
    assert copies(marked) == ["staging"]
    assert suggest_copies(marked) == []
    assert not [w for w in marked.warnings if w.code == "deployment_looks_like_a_copy"]
    live, copy = live_stack(marked), copy_stack(marked, "staging")
    assert len(live.resources) == len(copy.resources) == len(stack.resources) / 2
    assert [d.name for d in live.deployments] == ["base"]
    assert [d.role for d in copy.deployments] == ["live"]
    assert live_stack(copy) is copy
    with pytest.raises(KeyError):
        copy_stack(marked, "nope")


def test_the_evaluator_counts_the_live_system_only(tmp_path: Path) -> None:
    nat = '\nresource "aws_eip" "nat" { domain = "vpc" }\n'
    one = parse(tmp_path / "one", {"main.tf": BASE + nat})
    both = parse(
        tmp_path / "both",
        {"envs/prod/main.tf": BASE + nat, "envs/staging/main.tf": BASE + nat},
    )

    def total(stack: ParsedStack):
        found = shop_evaluator().evaluate(stack, version(stack).scenario, None)
        return found.estimate.totals.total_usd

    marked = arrange(both, SystemSettings(roles={"staging": "copy"}))
    assert total(one) > 0
    assert total(marked) == total(copy_stack(marked, "staging")) == total(one)
    assert total(both) > total(one)


def test_marking_a_deployment_as_a_copy_takes_it_out_of_the_price(tmp_path: Path) -> None:
    nat = '\nresource "aws_eip" "nat" { domain = "vpc" }\n'
    stack = parse(tmp_path, {"envs/prod/main.tf": BASE, "envs/staging/main.tf": BASE + nat})
    marked = arrange(stack, SystemSettings(roles={"staging": "copy"}))
    change = explain(version(stack, scenario=GIVEN_ONLY), version(marked, scenario=GIVEN_ONLY))
    assert_adds_up(change)
    assert {s.kind for s in change.steps} == {"remove"}


# -- versions ----------------------------------------------------------------------------------


def test_a_second_deployment_only_adds(tmp_path: Path) -> None:
    """A second root puts a prefix on every address; nothing that was there was edited."""
    alone = parse(tmp_path / "a", {"infra/main.tf": BASE})
    together = parse(tmp_path / "b", {"infra/main.tf": BASE, "photos/main.tf": PHOTOS})
    change = explain(version(alone, scenario=GIVEN_ONLY), version(together, scenario=GIVEN_ONLY))
    assert_adds_up(change)
    assert change.match.only_before == 0
    moved = [r for r in change.resources if r.status == "same"]
    assert {r.before_address for r in moved} == {r.address for r in alone.resources}
    others = [r for r in change.resources if r.status != "same"]
    assert {(r.status, r.deployment) for r in others} == {("added", "photos")}
    assert [(d.name, d.status) for d in change.deployments] == [
        ("base", "same"),
        ("photos", "added"),
    ]


def test_assembling_parts_read_apart_gives_the_same_system(tmp_path: Path) -> None:
    parts = [
        Part("base", "infra", parse(tmp_path / "a", {"main.tf": BASE})),
        Part("photos", "photos", parse(tmp_path / "b", {"main.tf": PHOTOS})),
    ]
    stack = assemble(parts, SystemSettings(), lambda: AT)
    assert [d.root for d in stack.deployments] == ["infra", "photos"]
    addresses = {r.address for r in stack.resources}
    assert "aws_vpc.main" in addresses  # the first of a framework keeps its addresses
    assert "photos:aws_instance.resize" in addresses
    assert ("photos:aws_instance.resize", "aws_subnet.a", "reads the output subnet_id") in linked(
        stack
    )


def test_a_kept_deployment_says_which_version_it_is_from(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"main.tf": BASE})
    kept = assemble([Part("base", ".", stack, kept_from="3c7af05")], SystemSettings(), lambda: AT)
    assert kept.deployments[0].kept_from == "3c7af05"


def test_a_name_without_its_deployment_means_the_first_that_has_it() -> None:
    stack = parse_stack(PHOTO_SHOP, ParseOptions())
    names = short_names(stack)
    assert names["aws_s3_bucket.media"] == "infra:aws_s3_bucket.media"
    assert names["aws_lambda_function.resize"] == "photos:aws_lambda_function.resize"
    turned = short_names(arrange(stack, SystemSettings(order=["staging"])))
    assert turned["aws_s3_bucket.media"] == "staging:aws_s3_bucket.media"
    copy = SystemSettings(order=["staging"], roles={"staging": "copy"})
    assert short_names(arrange(stack, copy))["aws_s3_bucket.media"] == "infra:aws_s3_bucket.media"


SHOP_CLUSTERS = {
    "eks": """
provider "aws" { region = "eu-west-1" }
resource "aws_eks_cluster" "main" { name = "shop" }
resource "aws_eks_node_group" "workers" {
  cluster_name   = aws_eks_cluster.main.name
  instance_types = ["m6i.large"]
}
""",
    "aks": """
provider "azurerm" {
  features {}
}
resource "azurerm_kubernetes_cluster" "main" {
  name     = "shop"
  location = "westeurope"
  default_node_pool {
    name       = "system"
    node_count = 1
    vm_size    = "Standard_D2s_v5"
  }
}
""",
    "gke": """
resource "google_container_cluster" "main" {
  name                     = "shop"
  location                 = "europe-west1"
  remove_default_node_pool = true
}
resource "google_container_node_pool" "workers" {
  cluster  = google_container_cluster.main.name
  location = "europe-west1"
}
""",
}


def test_clusters_of_one_name_on_three_clouds_keep_their_own_nodes(tmp_path: Path) -> None:
    for name, text in SHOP_CLUSTERS.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text(text)
    stack = parse_stack(tmp_path, ParseOptions())
    assert stack.links == []
    graph = build_graph(stack, Catalog.load_builtin())
    found = {c.address: [p.address for p in c.pools] for c in all_clusters(graph)}
    assert found == {
        "aks:azurerm_kubernetes_cluster.main": ["aks:azurerm_kubernetes_cluster.main"],
        "eks:aws_eks_cluster.main": ["eks:aws_eks_node_group.workers"],
        "gke:google_container_cluster.main": ["gke:google_container_node_pool.workers"],
    }


def test_a_node_pool_kept_apart_finds_the_cluster_of_its_own_cloud(tmp_path: Path) -> None:
    pool = 'provider "aws" { region = "eu-west-1" }\nresource "aws_eks_node_group" "more" {\n'
    texts = {
        "aks": SHOP_CLUSTERS["aks"],
        "eks": SHOP_CLUSTERS["eks"].partition('resource "aws_eks_node_group"')[0],
        "pools": pool + '  cluster_name = "shop"\n}\n',
    }
    for name, text in texts.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text(text)
    stack = parse_stack(tmp_path, ParseOptions())
    assert [(k.source, k.target) for k in stack.links] == [
        ("pools:aws_eks_node_group.more", "eks:aws_eks_cluster.main")
    ]


def all_clusters(graph: StackGraph) -> list[Cluster]:
    return find_clusters(graph.resources, graph.edges)


def test_another_deployment_that_comes_first_is_not_taken_for_the_one_before(
    tmp_path: Path,
) -> None:
    """Only the first deployment of a framework has no name in its addresses."""

    def disk(size: int, zone: str) -> str:
        return f"""
            provider "aws" {{ region = "ap-south-1" }}
            resource "aws_ebs_volume" "data" {{
              availability_zone = "{zone}"
              size              = {size}
              type              = "gp3"
            }}
        """

    template = """
        Resources:
          Data:
            Type: AWS::EC2::Volume
            Properties: {AvailabilityZone: ap-south-1a, Size: 100, VolumeType: gp3}
    """
    files = {"infra/main.tf": disk(100, "ap-south-1a"), "jobs/main.tf": disk(500, "ap-south-1b"),
             "infra-new/template.yaml": template}  # fmt: skip
    for name, text in files.items():
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text(dedent(text), encoding="utf-8")
    old, jobs, new = (
        parse_stack(tmp_path / name, ParseOptions()) for name in ("infra", "jobs", "infra-new")
    )
    names = SystemSettings(order=["base", "jobs"])
    before, after = (
        assemble([Part("base", "infra", base), Part("jobs", "jobs", jobs)], names, lambda: AT)
        for base in (old, new)
    )
    change = explain(version(before), version(after))
    assert change.steps == []
    assert {(r.before_address, r.address, r.status) for r in change.resources} == {
        ("aws_ebs_volume.data", "cloudformation.aws_ebs_volume.Data", "same"),
        ("jobs:aws_ebs_volume.data", "aws_ebs_volume.data", "same"),
    }
    # Its past is that of the resource it was, not of the one that had its address.
    versions = [("1", AT, version(before)), ("2", AT, version(after))]
    assert [v.status for v in resource_history(versions, "aws_ebs_volume.data")] == [
        "added",
        "same",
    ]


@pytest.mark.parametrize("kind", [PurePosixPath, PureWindowsPath])
def test_each_template_has_its_resources_on_every_system(
    tmp_path: Path, kind: type[PurePosixPath] | type[PureWindowsPath]
) -> None:
    template = """\
        Resources:
          Data:
            Type: AWS::EC2::Volume
            Properties: {Size: 100, AvailabilityZone: ap-south-1a}
    """
    names = ("stacks/a/one.yaml", "stacks/b/two.yaml")
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_text(dedent(template), encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    # The roots as pathlib gives them on Linux and macOS, and on Windows.
    found = with_roots(stack, {"cloudformation": [kind(n) for n in names]}, SystemSettings())
    assert sorted(d.root for d in found.deployments) == list(names)
    assert {r.deployment for r in found.resources} == {d.name for d in found.deployments}
