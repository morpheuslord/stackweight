"""A small AWS stack priced from rows in the live offer-file layout.

The CSV below copies the column titles and attribute values of the live AmazonEC2,
AmazonVPC and AWSDataTransfer ap-south-1 offer files (2026-12-23); the prices are made up.
Before the column names were mapped (``CapacityStatus``, ``Volume API Name``) and the data
transfer rules read the AWSDataTransfer list, the instance, its root volume and the load
balancer's public addresses all came out unpriced.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from stackweight.catalog import Catalog
from stackweight.cli.app import app
from stackweight.pricing.fetchers.aws import parse_offer_csv
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.snapshot_file import write_snapshot

_META = (
    '"FormatVersion","v1.0"\n"Disclaimer","test"\n"Publication Date","2026-12-23T00:00:00Z"\n'
    '"Version","1"\n"OfferCode","{service}"\n'
)
_PRICE = (
    '"SKU","OfferTermCode","RateCode","TermType","PriceDescription","EffectiveDate",'
    '"StartingRange","EndingRange","Unit","PricePerUnit","Currency","RelatedTo",'
)

EC2 = (
    _PRICE + '"Product Family","Instance Type","Tenancy","Operating System","License Model",'
    '"usageType","operation","CapacityStatus","Pre Installed S/W","Volume API Name",'
    '"Region Code","vCPU","Memory"\n'
    '"S1","JRTCKXETXF","S1.JRTCKXETXF.6YS6EN2CT7","OnDemand","t3.medium","2026-12-01","0",'
    '"Inf","Hrs","0.0448000000","USD","","Compute Instance","t3.medium","Shared","Linux",'
    '"No License required","APS3-BoxUsage:t3.medium","RunInstances","Used","NA","",'
    '"ap-south-1","2","4 GiB"\n'
    '"S2","JRTCKXETXF","S2.JRTCKXETXF.6YS6EN2CT7","OnDemand","gp3","2026-12-01","0","Inf",'
    '"GB-Mo","0.0912000000","USD","","Storage","","","","","APS3-EBS:VolumeUsage.gp3","","",'
    '"","gp3","ap-south-1","",""\n'
)
VPC = (
    _PRICE + '"Product Family","usageType","Region Code"\n'
    '"S3","JRTCKXETXF","S3.JRTCKXETXF.6YS6EN2CT7","OnDemand","ipv4","2026-12-01","0","Inf",'
    '"Hrs","0.0050000000","USD","","","APS3-PublicIPv4:InUseAddress","ap-south-1"\n'
)
TRANSFER = (
    _PRICE + '"Product Family","Transfer Type","usageType","From Region Code"\n'
    '"S4","JRTCKXETXF","S4.JRTCKXETXF.6YS6EN2CT7","OnDemand","out","2026-12-01","0","10240",'
    '"GB","0.1093000000","USD","","Data Transfer","AWS Outbound",'
    '"APS3-DataTransfer-Out-Bytes","ap-south-1"\n'
    '"S5","JRTCKXETXF","S5.JRTCKXETXF.6YS6EN2CT7","OnDemand","free","2026-12-01","0","100",'
    '"GB","0","USD","","Data Transfer","AWS Outbound","Global-DataTransfer-Out-Bytes",""\n'
)

STACK = """
provider "aws" { region = "ap-south-1" }
resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "a" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
  availability_zone = "ap-south-1a"
}
resource "aws_subnet" "b" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.2.0/24"
  availability_zone = "ap-south-1b"
}
resource "aws_instance" "api" {
  ami = "ami-1"
  instance_type = "t3.medium"
  subnet_id = aws_subnet.a.id
  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }
}
resource "aws_lb" "edge" {
  load_balancer_type = "application"
  subnets = [aws_subnet.a.id, aws_subnet.b.id]
}
"""


def _rows(text: str, service: str):
    lines = iter((_META.format(service=service) + text).splitlines(keepends=True))
    return list(parse_offer_csv(lines, service, "ap-south-1"))


def _estimate(tmp_path: Path) -> dict:
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "main.tf").write_text(STACK, encoding="utf-8")
    rows = _rows(EC2, "AmazonEC2") + _rows(VPC, "AmazonVPC")
    rows += _rows(TRANSFER, "AWSDataTransfer")
    snapshot = tmp_path / "aws.jsonl.gz"
    write_snapshot(rows, snapshot, provider="aws", source="test")
    out = tmp_path / "estimate.json"
    result = CliRunner().invoke(
        app,
        ["estimate", str(stack), "--prices", str(snapshot), "--format", "json", "--out", str(out)],
    )
    assert result.exit_code == 0, result.output
    return json.loads(out.read_text(encoding="utf-8"))


def _item(estimate: dict, address: str, component: str) -> dict:
    found = [
        i
        for i in estimate["line_items"]
        if i["address"] == address and i["component_id"] == component
    ]
    assert len(found) == 1, (address, component, estimate["line_items"])
    return found[0]


def test_instance_hours_and_root_volume_are_priced_from_live_columns(tmp_path: Path) -> None:
    estimate = _estimate(tmp_path)
    hours = _item(estimate, "aws_instance.api", "instance_hours")
    assert hours["priced"], hours["reason"]
    assert hours["price_skus"] == ["S1.JRTCKXETXF"]
    root = _item(estimate, "aws_instance.api", "root_volume_storage")
    assert root["priced"], root["reason"]
    assert float(root["quantity"]) == 30


def test_load_balancer_addresses_count_its_subnets(tmp_path: Path) -> None:
    """The subnet ids are known only after apply; the two referenced subnets still count."""
    item = _item(_estimate(tmp_path), "aws_lb.edge", "load_balancer_node_addresses")
    assert item["priced"], item["reason"]
    assert float(item["quantity"]) == 1460
    assert item["input_sources"]["subnet_count"] == "derived"


def test_egress_reads_the_data_transfer_list_without_the_free_allowance() -> None:
    rules = Catalog.load_builtin().hidden_rules("aws")
    rule = next(r for r in rules if r.id == "aws.internet_egress")
    price = rule.components[0].price
    assert price.service == "AWSDataTransfer"
    rows = _rows(TRANSFER, "AWSDataTransfer")
    matched = [r.sku for r in rows if filters_match(r.attributes, price.filters)]
    assert matched == ["S4.JRTCKXETXF"]
