"""Matrix 3: every format on every cloud, alone and together.

One small system per cloud is written in each format that can say it. What it costs is worked out
by hand from the price list, what it holds from its cores, and how long a request takes from the
textbook queue with two channels. Then the same systems are put together: two, four and eight
deployments, stages on other clouds, things that two of them declare, and a test copy.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pytest
import yaml
from support import fixture_snapshot as fixtures
from support import small_clusters as clusters
from support import small_systems as small
from support.full_matrix import some
from support.matrix_checks import (
    BASELINE,
    evaluate,
    evaluator,
    holds,
    in_region,
    read,
    waits_of_two,
)
from support.platform_prices import catalog as platform_catalog
from support.platform_prices import price_source as platform_prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.history.copies import evaluate_copies
from stackweight.history.system import Part, SystemSettings, assemble
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator

AT: Final = datetime(2026, 12, 25, tzinfo=UTC)
MONTH: Final = Decimal(730 * 3600)
RATE: Final = 200
"""Requests a second: half of what two servers of 2 vCPU do at 10 ms each."""
_WAITS: Final = {"aws": 5 + 3 + 2, "azure": 5, "gcp": 5}
"""Milliseconds a request waits for the bucket, the database and the queue."""


def _median(found: Evaluation) -> tuple[float, float]:
    assert found.load is not None
    entry = found.load.latency[0]
    assert entry.mean_ms is not None
    assert entry.p95_ms is not None
    return entry.mean_ms, entry.p95_ms


# -- one system in each format -------------------------------------------------------------------


def _usage(cloud: str) -> Decimal:
    """What 200 requests a second add a month, by hand."""
    requests = RATE * MONTH
    gigabytes = requests * 1000 / Decimal(2**30)
    if cloud == "aws":  # reads, messages after the free million, and egress after 100 GB
        out = min(gigabytes, Decimal(10240)) - 100
        return (requests + requests - 1_000_000) * Decimal("4e-7") + out * Decimal("0.1093")
    if cloud == "azure":  # reads by ten thousand, egress after 100 GB
        return requests / 10_000 * Decimal("0.004") + (gigabytes - 100) * Decimal("0.087")
    return requests * Decimal("4e-7")  # the extract has no price for Google's egress


@pytest.mark.parametrize(("cloud", "kind"), small.FORMATS, ids=lambda v: v)
def test_a_system(tmp_path: Path, cloud: str, kind: str) -> None:
    stack = read(small.system(tmp_path, cloud, kind))
    bill = small.CLOUDS[cloud]
    assert evaluate(stack).estimate.totals.total_usd == bill.at_rest
    busy = evaluate(stack, small.load_text(cloud, RATE))
    assert busy.load is not None
    assert [d.message for d in busy.load.diagnostics] == []
    assert float(busy.estimate.totals.total_usd) == pytest.approx(
        float(bill.at_rest + _usage(cloud)), rel=0.001
    )
    first, limit, until = holds(busy)
    assert bill.server in first
    assert limit == "cpu_ms_per_s"
    assert until == pytest.approx(2.0)
    mean, tail = _median(busy)
    assert mean == pytest.approx(waits_of_two(10, 0.5) + _WAITS[cloud], rel=0.01)
    # The simulator of this queue with these waits gives 49 to 62 ms for the slowest 5%.
    assert 1.5 * mean < tail < 3.5 * mean


SHOP: Final = {
    "terraform": fixtures.REALISTIC_TERRAFORM,
    "ansible": fixtures.REALISTIC_ANSIBLE,
    "cloudformation": fixtures.REALISTIC_CLOUDFORMATION,
    "cdk": fixtures.REALISTIC_CDK,
}
SITE: Final = {
    name: fixtures.FIXTURES / "stacks" / name / "azure_web"
    for name in ("terraform", "arm", "bicep")
}


def _kinds(found: Evaluation) -> set[tuple[str, float]]:
    """Every limit without its address: formats differ in it, and in what they call one group."""
    assert found.load is not None
    return {(u.label, round(u.use_peak, 9)) for u in found.load.limits}


@pytest.mark.parametrize(
    ("load", "versions"),
    [("aws_realistic", SHOP), ("azure_web", SITE)],
    ids=["shop-in-four-formats", "site-in-three-formats"],
)
def test_a_real_system_holds_the_same_in_each_format(
    load: str, versions: Mapping[str, Path]
) -> None:
    text = (fixtures.FIXTURES / "definitions" / f"{load}.yaml").read_text(encoding="utf-8")
    found = {name: evaluate(read(path), text) for name, path in versions.items()}
    first = found["terraform"]
    assert first.load is not None
    for name, other in found.items():
        assert other.load is not None
        assert _kinds(other) == _kinds(first), name
        for a, b in zip(first.load.latency, other.load.latency, strict=True):
            assert (a.action, a.mean_ms) == (b.action, pytest.approx(b.mean_ms)), name


@pytest.mark.xfail(
    strict=True,
    reason="load model: a selector over separate servers gives each request a part of its work on "
    "every one of them, not all of it on one",
)
def test_separate_servers_answer_like_a_group() -> None:
    """Four servers are four servers, whether ``count`` made them or a template lists them.

    A request runs on one of them, so its slowest 5% are the same in both. The group is right: the
    22 ms of work of an API call vary like chance does, so 5% take 66 ms (22 x ln 20) before any
    of its other waits, and separate servers give 64.7 ms for all of it.
    """
    text = fixtures.REALISTIC_DEFINITIONS.read_text(encoding="utf-8")
    group = evaluate(read(SHOP["terraform"]), text).load
    separate = evaluate(read(SHOP["cloudformation"]), text).load
    assert group is not None
    assert separate is not None
    for a, b in zip(group.latency, separate.latency, strict=True):
        assert a.p95_ms == pytest.approx(b.p95_ms, rel=0.05), a.action


# -- a service on a cluster ----------------------------------------------------------------------


def _on_cluster(root: Path, cluster: str, objects: str) -> ParsedStack:
    small.write(root, clusters.CLUSTERS[cluster])
    small.write(root, clusters.OBJECTS[objects]())
    return read(root)


_WAYS: Final = [(c, o) for c in ("eks", "aks", "gke", "self-managed") for o in clusters.OBJECTS] + [
    (c, "manifests")
    for c in ("eks-cloudformation", "eks-cdk", "eks-ansible", "aks-bicep", "aks-arm", "gke-ansible")
]


_ALWAYS: Final = [(c, "manifests") for c in ("eks", "aks", "gke", "self-managed")] + [
    ("eks", "kustomize"),
    ("gke", "helm"),
    ("eks-ansible", "manifests"),
]


@pytest.mark.parametrize(("cluster", "objects"), some(_WAYS, _ALWAYS))
def test_a_service_on_a_cluster(tmp_path: Path, cluster: str, objects: str) -> None:
    """Two pods of one core: 200 requests a second of 10 ms fill them, whatever runs them."""
    stack = _on_cluster(tmp_path, cluster, objects)
    service = "self-managed" if cluster == "self-managed" else cluster.partition("-")[0]
    own = clusters.DEFAULT_POOL if cluster == "gke-ansible" else 0
    assert evaluate(stack).estimate.totals.total_usd == clusters.AT_REST[service] + own
    busy = evaluate(stack, clusters.load_text(100))
    assert busy.load is not None
    assert [d.message for d in busy.load.diagnostics] == []
    assert holds(busy) == (clusters.WEB, "cpu_ms_per_s", pytest.approx(2.0))
    mean, _ = _median(busy)
    # No faster than the work itself, no slower than a pod that never bursts over its core.
    assert 10 < mean < 10 / (1 - 0.5)
    assert mean == pytest.approx(11.6, rel=0.05)


# -- platforms -----------------------------------------------------------------------------------

_CLOUDFLARE: Final = """
terraform {
  required_providers {
    cloudflare = { source = "cloudflare/cloudflare", version = "~> 5.0" }
  }
}
resource "cloudflare_workers_script" "edge" {
  account_id  = "0123456789abcdef0123456789abcdef"
  script_name = "edge"
  content     = "export default { fetch() { return new Response('ok') } }"
}
resource "cloudflare_r2_bucket" "media" {
  account_id = "0123456789abcdef0123456789abcdef"
  name       = "media"
}
"""
_VERCEL: Final = """
terraform {
  required_providers {
    vercel = { source = "vercel/vercel" }
  }
}
resource "vercel_project" "web" {
  name            = "web"
  framework       = "nextjs"
  resource_config = { function_default_regions = ["bom1"] }
}
"""
_WORKER_USE: Final = {
    "invocations_per_month": 30_000_000.0,
    "cpu_ms_per_month": 90_000_000.0,
}
_R2_USE: Final = {
    "stored_bytes": 510e9,
    "class_a_operations_per_month": 1_200_000.0,
    "class_b_operations_per_month": 25_000_000.0,
}
_VERCEL_USE: Final = {
    "requests_per_month": 20_000_000.0,
    "bytes_out_per_month": 0.0,
    "invocations_per_month": 0.0,
    "cpu_ms_per_month": 0.0,
    "avg_duration_ms": 0.0,
    "function_bytes_per_month": 0.0,
}


@pytest.mark.parametrize(
    ("files", "usage", "expected"),
    [
        # Workers Paid 5, (30M - 10M) x 0.30/M, (90M - 30M) ms x 0.02/M; R2 500 GB x 0.0185,
        # one whole million writes 4.50, 15M reads x 0.36/M.
        (
            {"edge/main.tf": _CLOUDFLARE},
            {"cloudflare_workers_script.edge": _WORKER_USE, "cloudflare_r2_bucket.media": _R2_USE},
            Decimal("31.35"),
        ),
        # The Pro plan's 20 is a credit that 44 of requests (20M x 2.20/M in Mumbai) uses up.
        ({"web/main.tf": _VERCEL}, {"vercel_project.web": _VERCEL_USE}, Decimal("44")),
        (
            {"edge/main.tf": _CLOUDFLARE, "web/main.tf": _VERCEL},
            {
                "edge:cloudflare_workers_script.edge": _WORKER_USE,
                "edge:cloudflare_r2_bucket.media": _R2_USE,
                "web:vercel_project.web": _VERCEL_USE,
            },
            Decimal("75.35"),
        ),
    ],
    ids=["cloudflare", "vercel", "cloudflare+vercel"],
)
def test_platforms(
    tmp_path: Path,
    files: Mapping[str, str],
    usage: dict[str, dict[str, float]],
    expected: Decimal,
) -> None:
    root = small.write(tmp_path / "code", files)
    engine = Evaluator(
        platform_catalog(), platform_prices(tmp_path), LibraryBenchmarks.load_builtin()
    )
    found = engine.evaluate(parse_stack(root, in_region()), BASELINE, None, usage=usage)
    unpriced = [(i.address, i.component_id) for i in found.estimate.line_items if not i.priced]
    assert unpriced == []
    assert found.estimate.totals.total_usd == expected


# -- several deployments -------------------------------------------------------------------------


def _named(files: Mapping[str, Any], name: str) -> dict[str, str]:
    """Give the things of a system the name of their deployment, and keep the code's own names."""
    texts = {n: t if isinstance(t, str) else json.dumps(t) for n, t in files.items()}
    names = re.compile(r'(?<!" ")(?<!group\.)\bshop(?=[-"\',}\s]|media)')
    return {n: names.sub(name, t).replace("web-", f"{name}-web-") for n, t in texts.items()}


def _together(root: Path, parts: Mapping[str, tuple[str, str]]) -> ParsedStack:
    """Write each part, a system or a cluster with its objects, in a folder of its own."""
    for name, (cloud, kind) in parts.items():
        if cloud == "cluster":
            small.write(root / name, clusters.CLUSTERS[kind])
            small.write(root / name, clusters.OBJECTS["manifests"]())
        else:
            small.write(root / name, _named(small.SYSTEMS[cloud, kind](), name))
    return read(root)


def _bill(cloud: str, kind: str) -> Decimal:
    return clusters.AT_REST[kind] if cloud == "cluster" else small.CLOUDS[cloud].at_rest


TOGETHER: Final[Mapping[str, Mapping[str, tuple[str, str]]]] = {
    "two-of-one-format": {"one": ("aws", "terraform"), "two": ("aws", "terraform")},
    "two-formats-one-cloud": {"one": ("aws", "terraform"), "two": ("azure", "terraform")},
    "two-clouds-two-formats": {"api": ("aws", "cdk"), "site": ("azure", "bicep")},
    "four": {
        "api": ("aws", "terraform"),
        "site": ("azure", "arm"),
        "batch": ("gcp", "ansible"),
        "store": ("cluster", "eks"),
    },
    "eight": {
        "api": ("aws", "terraform"),
        "site": ("azure", "arm"),
        "batch": ("gcp", "ansible"),
        "store": ("cluster", "eks"),
        "mail": ("azure", "bicep"),
        "pay": ("gcp", "terraform"),
        "desk": ("azure", "terraform"),
        "tills": ("azure", "ansible"),
    },
}


@pytest.mark.parametrize("name", some(TOGETHER, ["two-of-one-format", "four"]))
def test_deployments_together_cost_the_sum(tmp_path: Path, name: str) -> None:
    parts = TOGETHER[name]
    stack = _together(tmp_path, parts)
    assert stack.overlaps == []
    total = evaluate(stack).estimate.totals.total_usd
    assert total == sum(_bill(*part) for part in parts.values())


def _merged_load(*clouds: str) -> str:
    """One definition with an action for each cloud's servers."""
    documents = [yaml.safe_load(small.load_text(cloud, RATE)) for cloud in clouds]
    first = documents[0]
    first["actions"] = {
        f"view_{cloud}": d["actions"]["view"] for cloud, d in zip(clouds, documents, strict=True)
    }
    first["runtime"] = [entry for d in documents for entry in d["runtime"]]
    return str(yaml.safe_dump(first, sort_keys=False))


@pytest.mark.parametrize(
    "clouds",
    [("aws", "azure"), ("aws", "gcp"), ("azure", "gcp"), ("aws", "azure", "gcp")],
    ids="+".join,
)
def test_each_cloud_answers_as_if_alone(tmp_path: Path, clouds: tuple[str, ...]) -> None:
    formats = {"aws": "cloudformation", "azure": "bicep", "gcp": "terraform"}
    stack = _together(tmp_path / "all", {c: (c, formats[c]) for c in clouds})
    found = evaluate(stack, _merged_load(*clouds))
    assert found.load is not None
    expected = sum(small.CLOUDS[c].at_rest + _usage(c) for c in clouds)
    assert float(found.estimate.totals.total_usd) == pytest.approx(float(expected), rel=0.001)
    at_average = [e for e in found.load.latency if e.load == "average"]
    for entry, cloud in zip(at_average, clouds, strict=True):
        assert entry.mean_ms == pytest.approx(waits_of_two(10, 0.5) + _WAITS[cloud], rel=0.01)


def _part(root: Path, name: str, cloud: str, kind: str) -> Part:
    return Part(name, name, read(small.system(root / name, cloud, kind)))


@pytest.mark.parametrize(
    "stages",
    [("azure",), ("gcp",), ("azure", "gcp")],
    ids=["base-aws+azure", "base-aws+gcp", "base-aws+azure+gcp"],
)
def test_a_base_and_stages_on_other_clouds(tmp_path: Path, stages: tuple[str, ...]) -> None:
    """What the agent sends as a base and its stages is what one folder with all of them is."""
    kinds = {"aws": "ansible", "azure": "terraform", "gcp": "terraform"}
    parts = [_part(tmp_path, "base" if c == "aws" else c, c, kinds[c]) for c in ("aws", *stages)]
    system = assemble(parts, SystemSettings(order=["base", *stages]), lambda: AT)
    assert system.deployments[0].name == "base"
    found = evaluate(system, _merged_load("aws", *stages))
    expected = sum(small.CLOUDS[c].at_rest + _usage(c) for c in ("aws", *stages))
    assert float(found.estimate.totals.total_usd) == pytest.approx(float(expected), rel=0.001)


_SERVERS_ONLY: Final = {
    "aws": 2 * small.HOURS * Decimal("0.101") + 2 * 20 * Decimal("0.0912"),
    "azure": Decimal(0),
}
"""What a second declaration adds: servers have no name of their own on AWS, and do on Azure."""


@pytest.mark.parametrize(
    ("cloud", "one", "two"),
    [
        ("aws", "terraform", "cloudformation"),
        ("aws", "terraform", "ansible"),
        ("aws", "cdk", "cloudformation"),
        ("azure", "arm", "bicep"),
        ("azure", "terraform", "ansible"),
    ],
    ids=lambda v: v,
)
def test_what_two_declare_counts_once(tmp_path: Path, cloud: str, one: str, two: str) -> None:
    parts = [_part(tmp_path, "one", cloud, one), _part(tmp_path, "two", cloud, two)]
    stack = assemble(parts, SystemSettings(), lambda: AT)
    named = 3 if cloud == "aws" else 3 + (one == "terraform")
    assert len(stack.overlaps) == named, [o.address for o in stack.overlaps]
    total = evaluate(stack).estimate.totals.total_usd
    assert total == small.CLOUDS[cloud].at_rest + _SERVERS_ONLY[cloud]


@pytest.mark.parametrize(
    ("live", "copy"),
    [
        (("aws", "terraform"), ("aws", "terraform")),
        (("aws", "terraform"), ("aws", "cloudformation")),
        (("azure", "bicep"), ("azure", "arm")),
    ],
    ids=["same-format", "other-format", "azure"],
)
def test_a_test_copy(tmp_path: Path, live: tuple[str, str], copy: tuple[str, str]) -> None:
    """A copy adds nothing to the live total, and has the total and the limits of the live one."""
    parts = [_part(tmp_path, "live", *live), _part(tmp_path, "staging", *copy)]
    settings = SystemSettings(roles={"staging": "copy"}, copy_of={"staging": "live"})
    stack = assemble(parts, settings, lambda: AT)
    text = small.load_text(live[0], RATE)
    alone = evaluate(parts[0].stack, text)
    found = evaluate(stack, text)
    assert found.estimate.totals == alone.estimate.totals
    assert _kinds(found) == _kinds(alone)
    (own,) = evaluate_copies(evaluator(), stack, BASELINE, compile_definitions(text))
    assert own.evaluation.estimate.totals.total_usd == alone.estimate.totals.total_usd
    assert holds(own.evaluation)[1:] == holds(alone)[1:]


# -- the same place and the same tags, written as people write them ------------------------------


@pytest.mark.parametrize(
    ("cloud", "kind", "short", "written"),
    [
        ("azure", "terraform", '"eastus"', '"East US"'),
        ("azure", "ansible", "location: eastus", "location: East US"),
        ("azure", "arm", "eastus", "East US"),
        ("azure", "bicep", "eastus", "East US"),
        ("gcp", "terraform", '"US-CENTRAL1"', '"us-central1"'),
        ("gcp", "ansible", "location: US-CENTRAL1", "location: us-central1"),
    ],
    ids=lambda v: v if v.isalpha() and v.islower() else "",
)
def test_a_region_may_be_written_as_its_name(
    tmp_path: Path, cloud: str, kind: str, short: str, written: str
) -> None:
    small.system(tmp_path, cloud, kind)
    for path in tmp_path.rglob("*.*"):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(short, written), encoding="utf-8")
    assert any(written in p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.*"))
    found = evaluate(read(tmp_path), small.load_text(cloud, RATE))
    expected = float(small.CLOUDS[cloud].at_rest + _usage(cloud))
    assert float(found.estimate.totals.total_usd) == pytest.approx(expected, rel=0.001)


@pytest.mark.parametrize(
    ("cloud", "own", "shared"),
    [
        (
            "aws",
            'provider "aws" { region = "ap-south-1" }',
            'provider "aws" {\n  region = "ap-south-1"\n  default_tags {\n    tags = '
            '{ role = "web" }\n  }\n}',
        ),
        (
            "gcp",
            'region  = "us-central1"\n',
            'region  = "us-central1"\n  default_labels = { role = "web" }\n',
        ),
    ],
    ids=["aws-default_tags", "gcp-default_labels"],
)
def test_tags_set_for_all_resources_are_tags(
    tmp_path: Path, cloud: str, own: str, shared: str
) -> None:
    small.system(tmp_path, cloud, "terraform")
    path = tmp_path / "main.tf"
    text = path.read_text(encoding="utf-8")
    kept = [line for line in text.splitlines() if 'role = "web"' not in line]
    path.write_text("\n".join(kept).replace(own.rstrip(), shared.rstrip()), encoding="utf-8")
    found = evaluate(read(tmp_path), small.load_text(cloud, RATE))
    assert found.load is not None
    assert [d.message for d in found.load.diagnostics] == []
    assert holds(found)[2] == pytest.approx(2.0)


def test_a_group_with_tag_blocks_is_found_by_its_tags(tmp_path: Path) -> None:
    """``aws_autoscaling_group`` has one ``tag`` block for each tag and no ``tags``."""
    code = """
    provider "aws" { region = "ap-south-1" }
    resource "aws_launch_template" "web" { instance_type = "m6i.large" }
    resource "aws_autoscaling_group" "web" {
      min_size         = 2
      desired_capacity = 2
      max_size         = 2
      launch_template { id = aws_launch_template.web.id }
      tag {
        key                 = "role"
        value               = "web"
        propagate_at_launch = true
      }
    }
    resource "aws_s3_bucket" "media" { bucket = "shop-media" }
    resource "aws_sqs_queue" "jobs" { name = "shop-jobs" }
    resource "aws_db_instance" "main" {
      engine            = "postgres"
      instance_class    = "db.m6i.large"
      storage_type      = "gp3"
      allocated_storage = 100
    }
    """
    text = small.load_text("aws", RATE).replace("type: aws_instance", "type: aws_autoscaling_group")
    found = evaluate(read(small.write(tmp_path, {"main.tf": code})), text)
    assert found.load is not None
    assert [d.message for d in found.load.diagnostics] == []
    assert holds(found) == ("aws_autoscaling_group.web", "cpu_ms_per_s", pytest.approx(2.0))


def test_one_folder_is_the_same_as_its_parts(tmp_path: Path) -> None:
    folder = _together(tmp_path / "one", TOGETHER["four"])
    copied = tmp_path / "apart"
    shutil.copytree(tmp_path / "one", copied)
    parts = [Part(n, n, read(copied / n)) for n in ("api", "site", "batch")]
    parts.append(Part("store", "store", read(copied / "store")))
    apart = assemble(parts, SystemSettings(), lambda: AT)
    load = _merged_load("aws", "azure")
    a, b = evaluate(folder, load), evaluate(apart, load)
    assert a.estimate.totals == b.estimate.totals
    assert _kinds(a) == _kinds(b)
