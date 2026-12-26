"""What is asked about a system, and the load file the answers come to."""

import difflib
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml
from support.divided import ROUTES

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.define import Plan, parts_of, write_load
from stackweight.history.system import SystemSettings, arrange
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

STACKS = Path(__file__).parent.parent / "fixtures" / "stacks"
COPY = SystemSettings(roles={"staging": "copy"})


def read(path: Path) -> ParsedStack:
    stack = parse_stack(path, ParseOptions())
    names = [d.name for d in stack.deployments]
    return arrange(stack, COPY) if "staging" in names else stack


def keys(plan: Plan, answers: Mapping[str, str] | None = None) -> list[str]:
    return [q.key for q in plan.questions(answers or {}) if not q.settled]


def test_the_code_shows_what_calls_and_starts_what() -> None:
    parts = parts_of(read(STACKS / "cloudformation" / "serverless_app"))
    found = {w.key: w for w in parts.workers}
    assert set(found) == {
        *("add_photo", "follow_changes", "list_photos", "make_thumbnail", "nightly_report"),
    }
    assert found["add_photo"].path == ("cloudformation.aws_apigatewayv2_api.Api",)
    assert [s.key for d in found["make_thumbnail"].deliveries for s in d.way] == ["uploads"]
    assert found["nightly_report"].deliveries[0].schedule == "cron(0 2 * * ? *)"
    # Its role may only read the table, and only write the small pictures.
    uses = {u.store.key: (u.reads, u.writes) for u in found["make_thumbnail"].uses}
    assert uses == {
        "photos": (False, True),
        "thumbnails": (False, True),
        "uploads": (True, False),
    }


def test_a_request_goes_through_the_cdn_and_the_load_balancer() -> None:
    parts = parts_of(read(STACKS / "terraform" / "aws_realistic"))
    api = next(w for w in parts.workers if w.key == "api")
    assert api.path == ("aws_cloudfront_distribution.web", "aws_lb.edge")
    assert api.target == "aws_instance.api[*]"
    assert [u.store.kind for u in api.uses] == ["cache", "database"]


def test_databases_in_a_cluster_are_stores_and_not_the_application() -> None:
    parts = parts_of(read(STACKS / "kubernetes" / "shop"))
    assert ("sessions", "cache") in {(s.key, s.kind) for s in parts.stores}
    assert "sessions" not in {w.key for w in parts.workers}


def test_a_load_file_that_covers_everything_leaves_nothing_to_ask(photo_shop: Path) -> None:
    text = (photo_shop / "load.yaml").read_text()
    plan = Plan(parts_of(read(photo_shop)), text)
    assert plan.questions({}) == []
    assert plan.gaps() == []
    written = write_load(plan, {})
    assert (written.text, written.changed) == (text, False)


def test_only_the_new_service_is_asked_about(with_feed: Path) -> None:
    text = (with_feed / "load.yaml").read_text()
    plan = Plan(parts_of(read(with_feed)), text)
    asked = {q.key: q for q in plan.questions({})}
    assert list(asked) == [
        *("feed.service", "feed.region", "feed.node_type", "feed.from", "feed.times"),
    ]
    origin = asked["feed.from"]
    assert origin.ask == "How does work reach feed?"
    assert origin.settled
    assert origin.say(origin.suggestion or "") == "From events, when a photo is shared"
    assert asked["feed.times"].ask == "How many times does feed run for each photo?"
    assert asked["feed.region"].suggestion == "ap-south-1"
    assert plan.gaps() == ["what feed runs on", "how busy feed is"]


def test_the_answers_are_added_and_nothing_else_changes(with_feed: Path) -> None:
    text = (with_feed / "load.yaml").read_text()
    parts = parts_of(read(with_feed))
    written = write_load(Plan(parts, text), {"feed.times": "25", "feed.service": "gke"})
    assert written.clusters == {
        "k8s/feed": {
            "service": "gke",
            "region": "us-central1",
            "node_type": "e2-standard-4",
        }
    }
    assert written.follow == "share_photo"
    moved = difflib.ndiff(text.splitlines(), written.text.splitlines())
    assert not [line for line in moved if line.startswith("- ")]
    data = yaml.safe_load(written.text)
    assert data["actions"]["share_photo"]["then"] == [
        {"action": "run_feed", "times": 25, "through": "infra:aws_sqs_queue.events"}
    ]
    assert data["actions"]["run_feed"]["request"]["steps"][1:] == [
        {"do": "db_read", "to": "infra:aws_db_instance.primary"},
        {"do": "db_write", "to": "infra:aws_db_instance.primary"},
    ]
    # The next time there is only the cluster left, which is no part of the load file.
    again = Plan(parts, written.text)
    assert keys(again) == ["feed.service", "feed.region", "feed.node_type"]
    assert not write_load(again, {}).changed


def test_a_later_answer_depends_on_an_earlier_one(with_feed: Path) -> None:
    plan = Plan(parts_of(read(with_feed)), None)
    assert "feed.runs" not in keys(plan)
    first = keys(plan)
    assert first.index("users") < first.index("api.per_user") < first.index("feed.times")
    own = keys(plan, {"feed.service": "self-managed", "feed.machines": "own"})
    assert own[:5] == [
        *("feed.service", "feed.machines", "feed.node_cpu", "feed.node_memory_gib"),
        "feed.node_monthly_usd",
    ]


def test_a_part_without_work_is_said_once(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'resource "aws_instance" "web" {\n  ami = "ami-1"\n  instance_type = "t3.small"\n}\n'
        'resource "aws_instance" "bastion" {\n  ami = "ami-1"\n  instance_type = "t3.nano"\n}\n'
    )
    parts = parts_of(read(tmp_path))
    plan = Plan(parts)
    asked = {q.key: q for q in plan.questions({})}
    assert asked["web.from"].suggestion == "people"
    assert asked["bastion.from"].suggestion == "nothing"
    written = write_load(plan, {"web.per_user": "every minute"})
    data = yaml.safe_load(written.text)
    assert data["actions"]["run_bastion"]["rate"] == "0"
    assert data["drivers"]["web_requests_per_user"]["every"] == "minute"
    assert Plan(parts, written.text).questions({}) == []


def test_two_ways_to_the_same_queue_are_taken_together(with_feed: Path) -> None:
    text = (with_feed / "load.yaml").read_text()
    text = text.replace(
        "        - {do: object_get, to: aws_s3_bucket.media, receive: 40KB}",
        "        - {do: queue_message, to: aws_sqs_queue.events, share: 0.5}",
    )
    plan = Plan(parts_of(read(with_feed)), text)
    origin = next(q for q in plan.questions({}) if q.key == "feed.from")
    assert [c.value for c in origin.choices] == ["all", "share_photo", "view_photo", "nothing"]
    data = yaml.safe_load(write_load(plan, {"feed.times": "2"}).text)
    queue = "infra:aws_sqs_queue.events"
    assert data["actions"]["share_photo"]["then"] == [
        {"action": "run_feed", "times": 2, "through": queue}
    ]
    assert data["actions"]["view_photo"]["then"] == [{"action": "run_feed", "through": queue}]


def test_every_number_can_be_asked_again(with_feed: Path) -> None:
    parts = parts_of(read(with_feed))
    text = write_load(Plan(parts, (with_feed / "load.yaml").read_text()), {"feed.times": "25"}).text
    plan = Plan(parts, text, again=True)
    asked = {q.key: q.suggestion for q in plan.questions({})}
    assert asked["users"] == "200,000"
    assert asked["share_photo.then.0"] == "25"
    changed = write_load(plan, {"users": "5000", "share_photo.then.0": "40"}).text
    assert changed == text.replace("value: 200000", "value: 5000").replace("times: 25", "times: 40")


def test_a_share_is_asked_again_as_one_figure(with_feed: Path) -> None:
    parts = parts_of(read(with_feed))
    text = write_load(
        Plan(parts, (with_feed / "load.yaml").read_text()), {"feed.times": "0.2"}
    ).text
    assert "share: 0.2" in text
    plan = Plan(parts, text, again=True)
    asked = {q.key: q for q in plan.questions({})}
    assert asked["users"].ask == "How many people use it?"
    assert asked["share_photo.then.0"].suggestion == "0.2"
    assert asked["share_photo.then.0"].ask == "How many times does feed run for each photo?"
    assert write_load(plan, {"share_photo.then.0": "0.5"}).text == text.replace("0.2", "0.5")
    more = yaml.safe_load(write_load(plan, {"share_photo.then.0": "3"}).text)
    entry = more["actions"]["share_photo"]["then"][0]
    assert (entry["share"], entry["times"]) == (1, 3)


@pytest.mark.parametrize(
    "name",
    [
        *("terraform/aws_realistic", "terraform/aws_autoscaled", "terraform/azure_events"),
        *("terraform/azure_web_sql", "terraform/outside_app", "terraform/platforms"),
        *("terraform/gcp_gke", "terraform/edge_only", "ansible/aws_realistic"),
        *("cloudformation/serverless_app", "cloudformation/fargate_service"),
        *("cloudformation/three_tier", "cloudformation/data_pipeline", "cdk/aws_realistic"),
        *("bicep/azure_aks_platform", "kubernetes/shop", "arm/azure_web"),
    ],
)
def test_suggestions_alone_give_a_load_that_reaches_everything(name: str) -> None:
    stack = read(STACKS / name)
    parts = parts_of(stack)
    written = write_load(Plan(parts), {})
    again = Plan(parts, written.text)
    assert [q.key for q in again.questions({}) if not q.key.startswith("base.")] == []
    evaluator = Evaluator(
        Catalog.load_builtin(), SnapshotPriceSource.load([]), LibraryBenchmarks.load_builtin()
    )
    definitions = compile_definitions(written.text)
    load = evaluator.evaluate(
        stack, Scenario(name="s"), definitions, with_sweep=False, with_saturation=False
    ).load
    assert load is not None
    assert [d for d in load.diagnostics if d.level == "error"] == []
    assert [u for u in load.routing.unserved if u.reason == "no_match"] == []
    busy = {a for a, _ in ((u.address, u) for u in load.utilisation)}
    idle = [w.key for w, _ in written.added if not w.support and not w.members & busy]
    assert idle == []


def test_a_large_system_is_asked_about_quickly(tmp_path: Path) -> None:
    blocks = ['provider "aws" {\n  region = "us-east-1"\n}']
    for i in range(150):
        blocks.append(
            f'resource "aws_lambda_function" "f{i}" {{\n  function_name = "f{i}"\n'
            '  role = "arn:aws:iam::123456789012:role/x"\n  handler = "a.b"\n'
            f'  runtime = "python3.13"\n  environment {{\n    variables = {{ T = '
            f"aws_dynamodb_table.t{i}.name }}\n  }}\n}}\n"
            f'resource "aws_dynamodb_table" "t{i}" {{\n  name = "t{i}"\n'
            '  billing_mode = "PAY_PER_REQUEST"\n  hash_key = "id"\n'
            '  attribute {\n    name = "id"\n    type = "S"\n  }\n}\n'
        )
    (tmp_path / "main.tf").write_text("\n".join(blocks))
    parts = parts_of(read(tmp_path))
    written = write_load(Plan(parts), {})
    assert len(written.added) == 150


def test_the_urls_of_the_rules_are_suggested() -> None:
    parts = parts_of(read(ROUTES / "kubernetes_terraform"))
    urls = {w.key: w.urls for w in parts.workers}
    assert urls["web"] == ("GET https://shop.example.com/", "GET http://gw.example.com/")
    assert "GET https://shop.example.com/next" in urls["next"]
    text = write_load(Plan(parts, None), {}).text
    assert "'url' in place of 'path' and 'at': GET https://shop.example.com/, GET http" in text
    assert compile_definitions(text).doc.actions


def test_one_group_for_every_request_needs_no_url(photo_shop: Path) -> None:
    assert not any(w.urls for w in parts_of(read(photo_shop)).workers)
