"""A synthetic 500-resource AWS stack and definition set, for the performance test."""

from __future__ import annotations

from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from support.estimating import resource
from support.scenarios import make_stack

DEFINITIONS = """
version: 1
drivers:
  users: {kind: count, value: 100000}
  requests_per_user: {kind: rate, value: 20, per: users, every: day}
  peak_factor: {kind: count, value: 3}
actions:
  request:
    rate: "drivers.requests_per_user * drivers.users"
    ops: {api_request: 1, db_write: 1, db_read: 4, db_connection: 1, bytes_in: 4KiB, cpu_ms: 25}
    latency_ms: 80ms
  upload:
    rate: "drivers.requests_per_user * drivers.users * 0.1"
    ops: {api_request: 1, object_put: 1, bytes_in: 200KiB, push_notification: 1}
  view:
    rate: "drivers.requests_per_user * drivers.users * 0.5"
    ops: {object_get: 1, bytes_out: 200KiB}
relations:
  - op: api_request
    to: "aws_lb.public"
    then: {to: "aws_instance.api[*]", split: even}
  - op: bytes_in
    to: "aws_lb.public"
    then: {to: "aws_instance.api[*]", split: even}
  - op: cpu_ms
    to: "aws_instance.api[*]"
  - op: db_write
    to: "aws_db_instance.main"
  - op: db_connection
    to: "aws_db_instance.main"
  - op: db_read
    to: "aws_db_instance.replica[*]"
  - op: object_put
    to: "aws_s3_bucket.media"
  - op: object_get
    to: "aws_s3_bucket.media"
  - op: bytes_out
    to: "aws_s3_bucket.media"
  - op: push_notification
    via: "aws_nat_gateway.egress[*]"
    bytes_each: 2KiB
"""


def synthetic_stack() -> ParsedStack:
    """Return 500 resources across two zones.

    An API tier of 40 instances behind one load balancer, 360 worker instances, a database
    with 4 read replicas and 15 others, 20 buckets, 10 load balancers, 10 NAT gateways and
    40 security groups. The load definitions touch the API tier, the main database and
    replicas, one bucket and two NAT gateways; the rest only costs money.
    """
    zones = ("us-east-1a", "us-east-1b")
    items: list[Resource] = []

    def instance(address: str, i: int) -> Resource:
        return resource(
            address, "aws_instance", {"instance_type": "t9.fictional"}, zone=zones[i % 2]
        )

    items += [instance(f"aws_instance.api[{i}]", i) for i in range(40)]
    items += [instance(f"aws_instance.worker{g}[{i}]", i) for g in range(9) for i in range(40)]
    db = {"instance_class": "db.t3.medium"}
    items.append(resource("aws_db_instance.main", attrs=db))
    items += [resource(f"aws_db_instance.replica[{i}]", "aws_db_instance", db) for i in range(4)]
    items += [resource(f"aws_db_instance.db{n}", attrs=db) for n in range(15)]
    items.append(resource("aws_s3_bucket.media"))
    items += [resource(f"aws_s3_bucket.b{n}") for n in range(19)]
    items.append(resource("aws_lb.public"))
    items += [resource(f"aws_lb.lb{n}") for n in range(9)]
    items += [
        resource(f"aws_nat_gateway.egress[{i}]", "aws_nat_gateway", zone=zones[i]) for i in range(2)
    ]
    items += [resource(f"aws_nat_gateway.nat{n}", zone=zones[n % 2]) for n in range(8)]
    items += [resource(f"aws_security_group.sg{n}") for n in range(40)]
    return make_stack(items)


def synthetic_definitions() -> CompiledDefinitions:
    return compile_definitions(DEFINITIONS)
