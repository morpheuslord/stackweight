"""An app in AWS that uses much outside it, followed request by request.

The ``outside_app`` stack has Cloudflare in front of a load balancer that takes only
Cloudflare's addresses, a Vercel front end, Supabase, MongoDB Atlas, Upstash and R2, a worker
that calls Stripe and a mail service, and Athena over a lake in S3. Every total below is worked
out here from the published prices (AWS ap-south-1 on 2026-12-24, the copied pages for the
rest) and compared with what the evaluator says.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.access import access_map
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.graph.build import build_graph
from stackweight.graph.services import with_services
from stackweight.load.definitions import compile_definitions
from stackweight.load.requests import RequestTrace
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers import PriceRow
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

FIXTURES = Path(__file__).parents[1] / "fixtures"
ROWS = FIXTURES / "pricing" / "snapshots" / "aws_outside_app.rows.jsonl"
DEFINITIONS = compile_definitions(
    (FIXTURES / "definitions" / "outside_app.yaml").read_text(encoding="utf-8")
)

VIEWS = 20000 * 20 * 365 / 12
ORDERS = 20000 * 0.1 * 365 / 12
REPORTS = 2 * 730
GIB = 1024**3


@pytest.fixture(scope="module")
def stack() -> ParsedStack:
    return parse_stack(FIXTURES / "stacks" / "terraform" / "outside_app", ParseOptions())


@pytest.fixture(scope="module")
def result(stack: ParsedStack, tmp_path_factory: pytest.TempPathFactory) -> Evaluation:
    rows = [PriceRow.model_validate(json.loads(x)) for x in ROWS.read_text("utf-8").splitlines()]
    prices = price_source(tmp_path_factory.mktemp("prices"), rows)
    evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
    scenario = Scenario(name="baseline", is_baseline=True)
    return evaluator.evaluate(stack, scenario, DEFINITIONS, with_sweep=False)


@pytest.fixture(scope="module")
def traces(result: Evaluation) -> dict[str, RequestTrace]:
    assert result.load is not None
    return {t.action: t for t in result.load.requests}


def _aws() -> float:
    api_bytes = (200 + 500) + (2000 + 15000)  # what a view sends to and gets from the two stores
    worker_out, worker_in = 3000 + 2 * 4000 + 30000, 5000 + 2 * 500 + 1000
    to_queue, from_athena = ORDERS * 2000, REPORTS * 200_000  # no endpoint for either
    through_nat = VIEWS * api_bytes + ORDERS * (worker_out + worker_in) + to_queue + from_athena
    to_edge = VIEWS * 20000 + ORDERS * 1000
    internet = to_edge + VIEWS * 200 + ORDERS * (3000 + 30000)  # Upstash, Stripe and the mail
    in_region = VIEWS * (500 + 15000) + ORDERS * 2 * (4000 + 500)  # Atlas and Supabase
    balancer = to_edge + VIEWS * 1000 + ORDERS * 4000
    return (
        2 * (730 * 0.0583 + 30 * 0.0912)  # two m7g.large with 30 GB of gp3
        + 730 * 0.0239  # the load balancer, its two addresses and its capacity units
        + 2 * 730 * 0.005
        + balancer / GIB * 0.008
        + 730 * (0.056 + 0.005)  # the NAT gateway and its address
        + through_nat / GIB * 0.056
        + (internet / GIB - 100) * 0.1093  # the first 100 GB are free
        + in_region / GIB * 0.01
        + (VIEWS * api_bytes + to_queue) / 2 / GIB * 0.01 * 2  # half are in the other zone
        + 500 * 0.025  # the lake
        + 100000 * 0.0000004
        + ORDERS * 0.000005
        + REPORTS * 10e9 / 1024**4 * 5  # Athena reads 10 GB a report
        # Lambda, SQS and the logs stay inside the monthly free allowances.
    )


def _vercel() -> float:
    busy_hours = VIEWS * 0.085 / 3600
    return (
        20
        - 20  # the plan and the credit it comes with
        + VIEWS * 120000 / 1e9 * 0.20
        + VIEWS * 122000 / 1e9 * 0.25
        + VIEWS / 1e6 * (2.20 + 0.60)
        + VIEWS * 0.025 / 3600 * 0.14
        + busy_hours * 2 * 0.0116  # 2 GB while it computes and waits for the API
    )


def _cloudflare() -> float:
    reads = -(-VIEWS * 5 // 1e6) - 10  # whole millions, ten free
    return 25 + (200 - 10) * 0.0185 + reads * 0.36


BY_PROVIDER = {
    "aws": _aws(),
    "vercel": _vercel(),
    "cloudflare": _cloudflare(),
    "mongodbatlas": 730 * 0.58 + VIEWS * 15000 / 1e9 * 0.01,
    "supabase": 25 - 10 + 730 * 0.0206,  # 6 GB of disk and the traffic are included
    "upstash": VIEWS * 0.000002 + 0.25,
    "outside": 20 + (ORDERS - 50000) * 0.0009,  # the mail service, as the definitions price it
}


@pytest.mark.parametrize("provider", BY_PROVIDER)
def test_each_provider_matches_the_hand_calculation(result: Evaluation, provider: str) -> None:
    found = result.estimate.totals.by_provider[provider]
    assert float(found) == pytest.approx(BY_PROVIDER[provider], abs=0.01)


def test_the_total_is_their_sum_and_only_stripe_is_unknown(result: Evaluation) -> None:
    total = result.estimate.totals.total_usd
    assert float(total) == pytest.approx(sum(BY_PROVIDER.values()), abs=0.01)
    unknown = [i for i in result.estimate.line_items if not i.priced]
    assert [(i.address, i.monthly_usd) for i in unknown] == [("service.payments", None)]
    assert (unknown[0].reason or "").startswith("not_published")


def test_a_request_takes_the_time_of_its_steps(traces: dict[str, RequestTrace]) -> None:
    page = traces["open_page"]
    assert (page.compute_ms, page.handler_ms) == (25, 25 + 60)
    fulfil = traces["fulfil"]
    # Stripe 400, two writes of 8, 34 of work, then the mail and the upload side by side
    assert fulfil.handler_ms == 400 + 16 + 34 + 150
    assert [s.starts_ms for s in fulfil.steps] == [0, 400, 416, 450, 450]
    assert fulfil.inside


def test_a_request_counts_the_data_it_pulls_and_sends(traces: dict[str, RequestTrace]) -> None:
    browse = traces["browse"]
    assert (browse.body_bytes, browse.reply_bytes) == (1000, 20000)
    assert (browse.pulled_bytes, browse.pushed_bytes) == (17000, 700)
    assert browse.path == [["cloudflare_zone.shop"], ["aws_lb.api"]]
    assert browse.at == ["aws_instance.api[0]", "aws_instance.api[1]"]
    assert browse.steps[0].assumed == ["wait"]
    assert browse.steps[1].assumed == []


def test_the_cost_of_a_request_follows_what_it_uses(traces: dict[str, RequestTrace]) -> None:
    report = traces["report"]
    scan = report.steps[0]
    assert scan.scan_bytes == 10e9
    assert float(scan.usd_per_month or 0) == pytest.approx(
        REPORTS * (10e9 / 1024**4 * 5 + 200_000 / GIB * 0.056)  # and the reply through NAT
    )
    page = traces["open_page"]
    assert page.usd_per_million is not None and page.usd_per_month is not None
    assert float(page.usd_per_month) == pytest.approx(_vercel(), abs=0.01)
    assert float(page.usd_per_million) == pytest.approx(_vercel() / VIEWS * 1e6, abs=0.01)
    order = traces["order"]
    assert order.usd_per_month is not None
    parts = [order.path_usd_per_month, order.handler_usd_per_month]
    parts += [s.usd_per_month for s in order.steps]
    assert sum((p for p in parts if p is not None), Decimal(0)) == pytest.approx(
        order.usd_per_month
    )


def test_a_step_with_no_known_price_is_unknown_not_free(traces: dict[str, RequestTrace]) -> None:
    fulfil = traces["fulfil"]
    charge = next(s for s in fulfil.steps if s.targets == ["service.payments"])
    assert charge.usd_per_month is None
    assert fulfil.unpriced == ["service.payments"]
    assert fulfil.usd_per_month is not None and fulfil.usd_per_month > 0
    assert traces["browse"].unpriced == []


def test_traffic_between_platforms_is_added_up_per_direction(result: Evaluation) -> None:
    assert result.load is not None
    rows = {(p.source, p.target): p for p in result.load.platforms}
    # Every browse brings 15 KB back from the catalogue, on either of two servers.
    atlas = rows["mongodbatlas", "aws"]
    assert atlas.bytes_per_month == pytest.approx(VIEWS * 15_000)
    assert atlas.paths == 2
    items = [
        i
        for i in result.estimate.line_items
        if i.flow is not None and i.flow.source == "mongodbatlas_advanced_cluster.catalogue"
    ]
    assert atlas.monthly_usd == sum((i.monthly_usd or Decimal(0) for i in items), Decimal(0))
    assert float(atlas.monthly_usd) == pytest.approx(13.04, abs=0.01)
    assert ("aws", "cloudflare") in rows and ("aws", "aws") not in rows
    assert [p.bytes_per_month for p in result.load.platforms] == sorted(
        (p.bytes_per_month for p in result.load.platforms), reverse=True
    )


def test_calls_out_of_the_private_subnets_go_through_the_nat_gateway(result: Evaluation) -> None:
    assert result.load is not None
    routing = result.load.routing
    outside = {"service.payments", "service.mail", "supabase_project.main"}
    legs = [f for f in routing.flows if f.target in outside or f.source in outside]
    assert len(legs) == 6
    assert {f.via for f in legs} == {"aws_nat_gateway.main"}
    # The queue is outside the network too. The bucket has an endpoint in the route table.
    near = {f.target: f.via for f in routing.flows if f.target.startswith(("aws_s3", "aws_sqs"))}
    assert near == {"aws_s3_bucket.lake": None, "aws_sqs_queue.orders": "aws_nat_gateway.main"}


def test_a_declared_limit_shows_how_close_the_app_is(result: Evaluation) -> None:
    assert result.load is not None
    stripe = next(b for b in result.load.bottlenecks if b.address == "service.payments")
    assert stripe.util_peak == pytest.approx(2000 / 86400 / 100)


def test_addresses_in_settings_become_services(stack: ParsedStack) -> None:
    graph = build_graph(stack, catalog())
    found = [a for a in graph.resources if a.startswith("outside.")]
    assert found == ["outside.api.resend.com", "outside.api.stripe.com"]
    named = with_services(graph, DEFINITIONS.doc.services, catalog())
    assert not any(a.startswith("outside.") for a in named.resources)
    calls = {(e.source, e.target) for e in named.edges if e.attribute == "settings"}
    assert calls == {
        ("aws_lambda_function.orders", "service.payments"),
        ("aws_lambda_function.orders", "service.mail"),
    }


def test_the_load_balancer_takes_only_cloudflare(stack: ParsedStack) -> None:
    graph = build_graph(stack, catalog())
    found, checks = access_map(graph, [("cloudflare_zone.shop", "aws_lb.api")])
    assert [c.allowed for c in checks] == ["yes"]
    assert not [f for f in found.findings if f.address == "aws_lb.api"]


def test_every_step_the_load_takes_is_allowed(result: Evaluation) -> None:
    checked = {(c.source, c.target): c.allowed for c in result.access}
    assert set(checked.values()) == {"yes"}
    # An IAM policy for the queue, the way out through NAT for Stripe, a security group behind
    # the balancer.
    assert ("aws_instance.api[0]", "aws_sqs_queue.orders") in checked
    assert ("aws_lambda_function.orders", "service.payments") in checked
    assert ("aws_lb.api", "aws_instance.api[0]") in checked
