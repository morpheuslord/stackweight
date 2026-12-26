"""Links that pass through inputs, outputs and tables, and which row of a table is meant."""

from stackweight.models.values import Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.parsers.terraform.pointing import only_references, pointed_at

ROOT = """
    provider "aws" { region = "eu-west-1" }
    resource "aws_vpc" "main" {}
    resource "aws_subnet" "s" {
      for_each          = { a = 0, b = 1 }
      vpc_id            = aws_vpc.main.id
      availability_zone = "eu-west-1${each.key}"
    }
    locals {
      ids  = { for k, s in aws_subnet.s : k => s.id }
      rows = [{ net = "a", size = "t4g.small" }, { net = "b", size = "m7g.large" }]
      full = [for r in local.rows : merge(r, { subnet = local.ids[r.net] })]
    }
"""


def _links(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    return stack, {(e.source, e.attribute, e.target) for e in stack.edges}


def test_links_pass_through_module_inputs(tmp_path):
    stack, links = _links(
        tmp_path,
        {
            "main.tf": ROOT
            + """
            resource "aws_eks_cluster" "k" { name = "k" }
            module "app" {
              source  = "./app"
              vpc     = aws_vpc.main.id
              subnets = values(local.ids)
              cluster = aws_eks_cluster.k.name
            }
            """,
            "app/main.tf": """
            variable "vpc" {}
            variable "subnets" {}
            variable "cluster" {}
            module "deep" {
              source = "../deep"
              net    = var.subnets[1]
            }
            resource "aws_security_group" "g" { vpc_id = var.vpc }
            resource "aws_lb" "l" { subnets = var.subnets }
            resource "aws_eks_node_group" "n" { cluster_name = var.cluster }
            """,
            "deep/main.tf": 'variable "net" {}\n'
            'resource "aws_instance" "i" { subnet_id = var.net }\n',
        },
    )
    inside = {link for link in links if link[0].startswith("module.")}
    assert inside == {
        ("module.app.aws_security_group.g", "vpc_id", "aws_vpc.main"),
        ("module.app.aws_lb.l", "subnets", 'aws_subnet.s["a"]'),
        ("module.app.aws_lb.l", "subnets", 'aws_subnet.s["b"]'),
        ("module.app.aws_eks_node_group.n", "cluster_name", "aws_eks_cluster.k"),
        ("module.app.module.deep.aws_instance.i", "subnet_id", 'aws_subnet.s["b"]'),
    }
    server = next(r for r in stack.resources if r.type == "aws_instance")
    assert server.placement.subnet_id.value == 'aws_subnet.s["b"]'
    assert server.placement.zone.value == "eu-west-1b"


def test_only_the_row_of_a_table_that_is_meant(tmp_path):
    _, links = _links(
        tmp_path,
        {
            "main.tf": ROOT
            + """
            resource "aws_instance" "counted" {
              count         = length(local.full)
              instance_type = element(local.full, count.index).size
              subnet_id     = element(local.full, count.index).subnet
            }
            resource "aws_instance" "each" {
              for_each  = { for r in local.full : r.net => r }
              subnet_id = each.value.subnet
              dynamic "network_interface" {
                for_each = [each.value]
                content {
                  subnet_id   = network_interface.value.subnet
                  device_name = network_interface.value.size
                }
              }
            }
            """
        },
    )
    of_each = {link for link in links if link[0].startswith("aws_instance.each")}
    assert of_each == {
        (f'aws_instance.each["{k}"]', attribute, f'aws_subnet.s["{k}"]')
        for k in "ab"
        for attribute in ("for_each", "subnet_id", "network_interface")
    }
    counted = {(s, t) for s, _, t in links if s.startswith("aws_instance.counted")}
    assert counted == {
        ("aws_instance.counted[0]", 'aws_subnet.s["a"]'),
        ("aws_instance.counted[1]", 'aws_subnet.s["b"]'),
    }


def test_one_output_of_one_call(tmp_path):
    _, links = _links(
        tmp_path,
        {
            "main.tf": """
            provider "aws" { region = "eu-west-1" }
            module "net" {
              source   = "./net"
              for_each = toset(["x", "y"])
            }
            resource "aws_db_subnet_group" "one" { name = module.net["x"].group }
            resource "aws_db_subnet_group" "all" { name = join("", module.net_list[*].group) }
            module "net_list" {
              source = "./net"
              count  = 2
            }
            """,
            "net/main.tf": 'resource "aws_vpc" "v" {}\n'
            'resource "aws_security_group" "g" { name = "g" }\n'
            'output "vpc" { value = aws_vpc.v.id }\n'
            'output "group" { value = aws_security_group.g.name }\n',
        },
    )
    assert links == {
        ("aws_db_subnet_group.one", "name", 'module.net["x"].aws_security_group.g'),
        ("aws_db_subnet_group.all", "name", "module.net_list[0].aws_security_group.g"),
        ("aws_db_subnet_group.all", "name", "module.net_list[1].aws_security_group.g"),
    }


def test_direct_references_stay_beside_a_known_one(tmp_path):
    _, links = _links(
        tmp_path,
        {
            "main.tf": """
            provider "aws" { region = "eu-west-1" }
            resource "aws_s3_bucket" "a" {}
            resource "aws_s3_bucket" "b" { bucket = "b" }
            resource "aws_lambda_function" "f" {
              environment {
                variables = { A = aws_s3_bucket.a.arn, B = aws_s3_bucket.b.bucket }
              }
            }
            """
        },
    )
    assert {target for source, _, target in links} == {"aws_s3_bucket.a", "aws_s3_bucket.b"}


def test_addresses_in_a_value():
    one = Unknown.of("x").with_text('${module.m["a.b"].aws_vpc.v.id}')
    many = Unknown.of("known after apply: aws_vpc.v[0].id").merge(
        Unknown.of("known after apply: aws_vpc.v[1].id")
    )
    text = Unknown.of("x").with_text("${aws_a.x.arn}/${aws_b.y.name}")
    assert pointed_at([one, {"k": many}, text, "aws_c.z.id"]) == [
        'module.m["a.b"].aws_vpc.v',
        "aws_vpc.v[0]",
        "aws_vpc.v[1]",
        "aws_a.x",
        "aws_b.y",
    ]
    assert only_references([one, [one]])
    assert not only_references([one, text])
    assert not only_references([one, "a"])
    assert not only_references([])
