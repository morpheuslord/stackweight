"""Who can reach what and what each role may do, on a stack only Cloudflare may enter."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import catalog

from stackweight.access import AccessMap, PathCheck, access_map
from stackweight.graph.build import StackGraph, build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STACKS = Path(__file__).parents[1] / "fixtures" / "stacks"
API, DB, EDGE = "aws_instance.api", "aws_db_instance.main", "aws_lb.edge"
WORKER = "aws_lambda_function.worker"


def graph_of(stack: Path) -> StackGraph:
    return build_graph(parse_stack(stack, ParseOptions()), catalog())


def graph_from(tmp_path: Path, text: str) -> StackGraph:
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "main.tf").write_text(text, encoding="utf-8")
    return graph_of(stack)


@pytest.fixture(scope="module")
def edge_only() -> StackGraph:
    return graph_of(STACKS / "terraform" / "edge_only")


@pytest.fixture(scope="module")
def edge_map(edge_only: StackGraph) -> AccessMap:
    return access_map(edge_only)[0]


@pytest.mark.parametrize(
    ("address", "level", "public"),
    [
        (EDGE, "cloudflare", True),
        ("aws_lb.site", "cloudfront", True),
        ("aws_instance.bastion", "internet", True),
        (API, "network", False),
        (DB, "network", False),
        ("aws_s3_bucket.media", "closed", True),
    ],
)
def test_how_far_each_resource_can_be_reached_from(
    edge_map: AccessMap, address: str, level: str, public: bool
) -> None:
    reach = edge_map.reach_of(address)
    assert reach is not None
    assert (reach.level, reach.public_address) == (level, public)


def test_origins_name_the_rule_and_the_ports(edge_map: AccessMap) -> None:
    reach = edge_map.reach_of(DB)
    assert reach is not None
    (origin,) = reach.origins
    assert origin.kind == "group"
    assert origin.name == "aws_security_group.api"
    assert origin.ports == "5432"
    assert origin.via == "aws_vpc_security_group_ingress_rule.db_from_api"


def test_permissions_follow_the_role_to_the_resource(edge_map: AccessMap) -> None:
    held = {(p.holder, *p.actions): p for p in edge_map.permissions}
    media = held[API, "s3:GetObject", "s3:PutObject"]
    assert media.targets == ["aws_s3_bucket.media"]
    assert media.role == "aws_iam_role.api"
    jobs = held[WORKER, "sqs:SendMessage"]
    assert jobs.targets == ["aws_sqs_queue.jobs"]
    assert held[API, "dynamodb:*"].resource == "*"
    assert all(p.known for p in edge_map.permissions)


def test_findings_are_in_order_of_weight(edge_map: AccessMap) -> None:
    assert [(f.severity, f.code, f.address) for f in edge_map.findings] == [
        ("warning", "admin_port_open", "aws_instance.bastion"),
        ("info", "no_way_out", WORKER),
        ("info", "wildcard_permission", API),
    ]


def _checks(graph: StackGraph, *paths: tuple[str, str]) -> list[PathCheck]:
    return access_map(graph, paths)[1]


@pytest.mark.parametrize(
    ("source", "target", "allowed", "reason"),
    [
        (EDGE, API, "yes", None),
        (EDGE, DB, "no", "no rule of aws_security_group.db lets it in"),
        (API, DB, "no", "aws_security_group.api allows nothing out"),
        (API, "aws_s3_bucket.media", "yes", None),
        (WORKER, "aws_sqs_queue.jobs", "yes", None),
        (WORKER, "aws_s3_bucket.media", "no", "no policy of its role covers"),
        ("aws_instance.bastion", "aws_sqs_queue.jobs", "no", "it has no role"),
        ("not.there", API, "yes", None),
    ],
)
def test_a_path_the_load_uses_is_checked_against_the_rules(
    edge_only: StackGraph, source: str, target: str, allowed: str, reason: str | None
) -> None:
    (check,) = _checks(edge_only, (source, target))
    assert check.allowed == allowed, check
    assert (reason is None) == (check.reason is None)
    assert reason is None or reason in str(check.reason)


def test_a_refused_path_is_a_finding(edge_only: StackGraph) -> None:
    found, _ = access_map(edge_only, [(WORKER, "aws_s3_bucket.media")])
    (finding,) = [f for f in found.findings if f.code == "path_not_allowed"]
    assert finding.related == ["aws_s3_bucket.media"]
    assert "uses aws_s3_bucket.media in the load" in finding.message


NETWORK = """
provider "aws" { region = "ap-south-1" }
resource "aws_vpc" "v" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "s" {
  vpc_id = aws_vpc.v.id
  cidr_block = "10.0.1.0/24"
  map_public_ip_on_launch = true
}
resource "aws_security_group" "web" {
  vpc_id = aws_vpc.v.id
  ingress {
    from_port = 443
    to_port = 443
    protocol = "tcp"
    cidr_blocks = CIDRS
  }
  egress {
    from_port = 0
    to_port = 0
    protocol = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_lb" "web" {
  subnets = [aws_subnet.s.id]
  security_groups = [aws_security_group.web.id]
}
resource "cloudflare_dns_record" "www" {
  zone_id = "z"
  name = "www"
  type = "CNAME"
  ttl = 1
  proxied = true
  content = aws_lb.web.dns_name
}
"""


@pytest.mark.parametrize(
    ("cidrs", "level", "finding"),
    [
        ('["0.0.0.0/0"]', "internet", True),
        ('["173.245.48.0/20", "104.16.0.0/13", "2400:cb00::/32"]', "cloudflare", False),
        ('["173.245.48.0/20", "8.8.8.0/24"]', "addresses", False),
        ('["10.1.0.0/16"]', "network", False),
        ("[aws_vpc.v.cidr_block]", "network", False),
        ("var.not_declared", "unknown", False),
    ],
)
def test_an_origin_behind_cloudflare_should_take_only_cloudflare(
    tmp_path: Path, cidrs: str, level: str, finding: bool
) -> None:
    found, _ = access_map(graph_from(tmp_path, NETWORK.replace("CIDRS", cidrs)))
    reach = found.reach_of("aws_lb.web")
    assert reach is not None
    assert reach.level == level
    assert reach.front == ["cloudflare_dns_record.www"]
    messages = [f.message for f in found.findings if f.code == "origin_open"]
    assert bool(messages) == finding
    assert all("traffic can go around Cloudflare" in m for m in messages)


ROLE = """
provider "aws" { region = "ap-south-1" }
resource "aws_dynamodb_table" "orders" {
  name = "orders"
  hash_key = "id"
  attribute {
    name = "id"
    type = "S"
  }
}
resource "aws_iam_role" "fn" {
  name = "fn"
  assume_role_policy = "{}"
}
resource "aws_lambda_function" "fn" {
  function_name = "fn"
  role = aws_iam_role.fn.arn
}
"""
ATTACH = """
resource "aws_iam_role_policy_attachment" "a" {{
  role = aws_iam_role.fn.name
  policy_arn = {arn}
}}
"""
OWN_POLICY = """
resource "aws_iam_policy" "p" {{
  policy = {policy}
}}
"""


@pytest.mark.parametrize(
    ("policy", "arn", "answer"),
    [
        (None, '"arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess"', "yes"),
        (None, '"arn:aws:iam::aws:policy/AdministratorAccess"', "yes"),
        (None, '"arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"', "no"),
        (None, '"arn:aws:iam::123456789012:policy/company-policy"', "unknown"),
        (
            'jsonencode({Statement = [{Effect = "Allow", Action = ["dynamodb:GetItem"], '
            'Resource = "arn:aws:dynamodb:ap-south-1:123456789012:table/orders"}]})',
            "aws_iam_policy.p.arn",
            "yes",
        ),
        (
            'jsonencode({Statement = [{Effect = "Allow", Action = ["dynamodb:GetItem"], '
            'Resource = "arn:aws:dynamodb:ap-south-1:123456789012:table/other"}]})',
            "aws_iam_policy.p.arn",
            "no",
        ),
        (
            'jsonencode({Statement = [{Effect = "Deny", Action = "dynamodb:DeleteItem", '
            "Resource = aws_dynamodb_table.orders.arn}]})",
            "aws_iam_policy.p.arn",
            "unknown",
        ),
        ("var.not_declared", "aws_iam_policy.p.arn", "unknown"),
    ],
)
def test_policies_in_each_form(tmp_path: Path, policy: str | None, arn: str, answer: str) -> None:
    text = ROLE + ATTACH.format(arn=arn) + (OWN_POLICY.format(policy=policy) if policy else "")
    graph = graph_from(tmp_path, text)
    (check,) = _checks(graph, ("aws_lambda_function.fn", "aws_dynamodb_table.orders"))
    assert check.permission == answer, check


def test_full_administrator_access_is_a_warning(tmp_path: Path) -> None:
    text = ROLE + ATTACH.format(arn='"arn:aws:iam::aws:policy/AdministratorAccess"')
    found, _ = access_map(graph_from(tmp_path, text))
    (finding,) = [f for f in found.findings if f.code == "wildcard_permission"]
    assert finding.severity == "warning"
    assert "may do everything on every resource" in finding.message


@pytest.mark.parametrize(
    ("route", "answer"),
    [
        ("nat_gateway_id = aws_nat_gateway.n.id", "yes"),
        ("gateway_id = aws_internet_gateway.i.id", "no"),
    ],
)
def test_a_function_in_a_network_needs_a_nat_gateway(
    tmp_path: Path, route: str, answer: str
) -> None:
    text = f"""
provider "aws" {{ region = "ap-south-1" }}
resource "aws_vpc" "v" {{ cidr_block = "10.0.0.0/16" }}
resource "aws_internet_gateway" "i" {{ vpc_id = aws_vpc.v.id }}
resource "aws_subnet" "s" {{ vpc_id = aws_vpc.v.id }}
resource "aws_nat_gateway" "n" {{ subnet_id = aws_subnet.s.id }}
resource "aws_route_table" "t" {{ vpc_id = aws_vpc.v.id }}
resource "aws_route" "out" {{
  route_table_id = aws_route_table.t.id
  destination_cidr_block = "0.0.0.0/0"
  {route}
}}
resource "aws_route_table_association" "a" {{
  subnet_id = aws_subnet.s.id
  route_table_id = aws_route_table.t.id
}}
resource "aws_security_group" "g" {{
  egress {{
    from_port = 0
    to_port = 0
    protocol = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }}
}}
resource "aws_lambda_function" "fn" {{
  function_name = "fn"
  vpc_config {{
    subnet_ids = [aws_subnet.s.id]
    security_group_ids = [aws_security_group.g.id]
  }}
}}
resource "aws_lambda_function" "free" {{ function_name = "free" }}
"""
    graph = graph_from(tmp_path, text)
    inside, free = _checks(
        graph,
        ("aws_lambda_function.fn", "api.stripe.com"),
        ("aws_lambda_function.free", "api.stripe.com"),
    )
    assert inside.network == answer
    assert free.network == "yes"
    assert any(f.code == "no_way_out" for f in access_map(graph)[0].findings) == (answer == "no")


def test_terraform_and_ansible_give_the_same_map() -> None:
    """The realistic stack is written both ways; its rules must read the same."""
    maps = [
        access_map(graph_of(STACKS / tool / "aws_realistic"))[0]
        for tool in ("terraform", "ansible")
    ]
    shapes = [
        sorted(
            (r.level, str(r.public_address), sorted(o.ports for o in r.origins), bool(r.front))
            for r in m.reach
        )
        for m in maps
    ]
    assert shapes[0] == shapes[1]
    codes = [[(f.code, f.severity) for f in m.findings] for m in maps]
    assert codes[0] == codes[1] == [("origin_open", "warning")]
