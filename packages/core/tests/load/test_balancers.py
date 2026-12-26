"""What the balancers in the code do with a request, by platform (stackweight.load.balancers).

The stacks are in ``fixtures/stacks/routes``, one for each platform or format. The shares in the
tests are worked out by hand from the weights in them.
"""

from __future__ import annotations

import contextlib
import functools

import pytest
from hypothesis import given
from hypothesis import strategies as st
from support.divided import ROUTES
from support.history import shop

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.load.balancers import (
    Balancer,
    Followed,
    Pattern,
    Pick,
    RequestLine,
    RequestLineError,
    follow,
    live_shares,
    read_balancers,
    urls_of,
)
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

DEPLOYMENT = "kubernetes.kubernetes_deployment.shop/"


@functools.cache
def balancers(platform: str) -> tuple[Balancer, ...]:
    stack = parse_stack(ROUTES / platform, ParseOptions())
    return tuple(read_balancers(build_graph(stack, Catalog.load_builtin())))


def ask(platform: str, url: str, **headers: str) -> Followed:
    request = RequestLine.read(url, {k.replace("_", "-"): v for k, v in headers.items()})
    return follow(balancers(platform), request)


def shares(found: Followed) -> dict[str, float]:
    """Return the share of each group that answers, by the first of its addresses."""
    assert not found.problem, found.problem
    ways = [w for w in found.ways if not w.mirror and w.share > 0]
    out = {w.answered or w.missing or w.at[0]: round(w.share, 6) for w in ways}
    assert len(out) == len(ways)
    return out


BLUE, GREEN = "aws_autoscaling_group.blue", "aws_autoscaling_group.green"
AWS = [
    # Weights 90 and 10 of the listener's default action, behind a record and a distribution.
    ("https://www.example.com/", {BLUE: 0.9, GREEN: 0.1}),
    # /api/* of the rule with priority 10; two servers written with count are one group.
    ("www.example.com/api/cart", {"aws_instance.api[0]": 1.0}),
    # The first origin of a group takes everything while it answers.
    ("www.example.com/static/app.js", {"aws_s3_bucket.files": 1.0}),
    # Records 1 : 3; the first leads to the listener with 90 : 10, the other to the servers.
    ("app.example.com/", {BLUE: 0.225, GREEN: 0.025, "aws_instance.api[0]": 0.75}),
    # A full route before a greedy one, whatever their order in the code.
    ("items.example.com/items/3", {"aws_lambda_function.read": 1.0}),
    ("POST items.example.com/items/3", {"aws_instance.api[0]": 1.0}),
    ("items.example.com/other/3/4", {"aws_instance.api[0]": 1.0}),
]


@pytest.mark.parametrize(("url", "expected"), AWS)
def test_aws(url: str, expected: dict[str, float]) -> None:
    assert shares(ask("aws", url)) == expected


def test_the_way_names_every_balancer_and_rule() -> None:
    way = ask("aws", "https://www.example.com/api/cart").ways[0]
    assert way.path == ("aws_cloudfront_distribution.site", "aws_lb.main")
    assert way.at == ("aws_instance.api[0]", "aws_instance.api[1]")
    assert way.rules == (
        ("aws_route53_record.www", "record"),
        ("aws_cloudfront_distribution.site", "default behaviour"),
        ("aws_lb_listener_rule.api", "priority 10"),
    )


def test_a_header_rule_needs_the_header() -> None:
    assert shares(ask("aws", "https://www.example.com/api/1", x_beta="yes-1")) == {GREEN: 1.0}
    assert BLUE not in shares(ask("aws", "https://www.example.com/api/1", x_beta="no"))


def test_a_rule_for_some_networks_is_passed_over_and_said() -> None:
    found = ask("aws", "https://www.example.com/admin")
    assert shares(found) == {BLUE: 0.9, GREEN: 0.1}
    assert any("only for 10.0.0.0/8" in note for note in found.notes)


def test_a_redirect_reaches_nobody() -> None:
    main = [b for b in balancers("aws") if b.address == "aws_lb.main"]
    found = follow(main, RequestLine.read("http://shop.example.com/"))
    assert shares(found) == {"a redirect": 1.0}
    # Without a scheme the listener that serves is meant.
    assert BLUE in shares(follow(main, RequestLine.read("shop.example.com/")))


def test_an_origin_group_fails_over_for_reads_only() -> None:
    read = ask("aws", "GET www.example.com/static/a").ways
    write = ask("aws", "PUT www.example.com/static/a").ways
    assert all(p.fails_over for w in read for p in w.picks if p.key in ("files", "spare"))
    assert not any(p.fails_over for w in write for p in w.picks if p.key in ("files", "spare"))


def test_weighted_target_groups_do_not_fail_over() -> None:
    main = [b for b in balancers("aws") if b.address == "aws_lb.main"]
    ways = follow(main, RequestLine.read("GET /")).ways
    picks = [w.picks for w in ways]
    assert live_shares(picks, [False, True], [1, 1]) == pytest.approx([0.9, 0.1])


def test_several_ways_in_are_said_and_none_is_picked() -> None:
    found = ask("aws", "GET /")
    assert not found.ways
    assert "may come in at" in found.problem


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "GET shop.example.com/api/x",
            {
                "cloudformation.aws_autoscaling_group.AsgBlue": 0.9,
                "cloudformation.aws_ecs_service.Svc": 0.1,
            },
        ),
        ("GET shop.example.com/", {"the answer 404": 1.0}),
        ("GET /items/4", {"cloudformation.aws_lambda_function.Fn": 1.0}),
    ],
)
def test_cloudformation(url: str, expected: dict[str, float]) -> None:
    assert shares(ask("cloudformation", url)) == expected


def test_ansible() -> None:
    servers = "ansible.site.ec2_instance.aws_instance[0]"
    other = "ansible.site.ec2_instance_2.aws_instance"
    assert shares(ask("ansible", "GET /api/1")) == {servers: 0.75, other: 0.25}
    assert shares(ask("ansible", "GET /g")) == {other: 1.0}
    assert shares(ask("ansible", "GET /")) == {servers: 1.0}


def test_cloudfront_written_with_ansible() -> None:
    found = follow(
        read_balancers(build_graph(shop("ansible"), Catalog.load_builtin())),
        RequestLine.read("https://shop.example.com/media/1.jpg"),
    )
    assert shares(found) == {"ansible.site.uploads_bucket.aws_s3_bucket": 1.0}


def test_google() -> None:
    api = ask("google", "shop.example.com/api/1")
    a, b = (f"google_compute_region_instance_group_manager.{n}" for n in "ab")
    assert shares(api) == {a: 0.95, "google_cloud_run_v2_service.s": 0.05}
    # 4 instances at 100 a second against 2 at 100 with a scaler of 0.5: 400 to 100.
    web = ask("google", "shop.example.com/")
    assert shares(web) == {a: 0.8, b: 0.2}
    # A group that grows gets more; one that is down leaves the list.
    picks = [w.picks for w in web.ways]
    assert live_shares(picks, [True, True], [4, 8]) == pytest.approx([0.5, 0.5])
    assert live_shares(picks, [False, True], [4, 2]) == pytest.approx([0.0, 1.0])
    # A share of the URL map stays with its service.
    assert live_shares([w.picks for w in api.ways], [True, False], [4, 1])[1] == 0.05


def test_azure() -> None:
    blue, green = "azurerm_linux_web_app.blue", "azurerm_linux_web_app.green"
    assert shares(ask("azure", "gw.example.com/api/1")) == {green: 1.0}  # capitals don't count
    servers = "azurerm_linux_virtual_machine_scale_set.vmss"
    assert shares(ask("azure", "gw.example.com/")) == {servers: 1.0}
    manager = ask("azure", "shop.trafficmanager.net/")
    assert shares(manager) == {blue: 1.0}
    assert live_shares([w.picks for w in manager.ways], [False, True], [1, 1]) == [0.0, 1.0]
    door = [b for b in balancers("azure") if "frontdoor" in b.address]
    ways = follow(door, RequestLine.read("GET /x")).ways
    assert [w.share for w in ways] == pytest.approx([0.9, 0.1])
    assert live_shares([w.picks for w in ways], [False, True], [1, 1]) == [0.0, 1.0]
    balancer = [b for b in balancers("azure") if b.address == "azurerm_lb.lb"]
    assert shares(follow(balancer, RequestLine.read("tcp://10.0.0.4:5000"))) == {servers: 1.0}


def test_arm() -> None:
    app = "arm.azurerm_linux_web_app.app"
    assert shares(ask("arm", "GET /api/1")) == {app: 1.0}
    gateway = [b for b in balancers("arm") if "gateway" in b.address]
    found = follow(gateway, RequestLine.read("GET /"))
    assert shares(found) == {"arm.azurerm_linux_virtual_machine_scale_set.vm": 1.0}
    outside = "arm.azurerm_traffic_manager_external_endpoint.tm/b"
    assert shares(ask("arm", "shop.trafficmanager.net/")) == {app: 0.75, outside: 0.25}


STABLE, CANARY = f"{DEPLOYMENT}web", f"{DEPLOYMENT}web-canary"


@pytest.mark.parametrize(
    ("url", "headers", "expected"),
    [
        # ingress-nginx: a canary with weight 10.
        ("shop.example.com/x", {}, {STABLE: 0.9, CANARY: 0.1}),
        ("shop.example.com/x", {"x_canary": "always"}, {CANARY: 1.0}),
        ("shop.example.com/x", {"x_canary": "never"}, {STABLE: 1.0}),
        # The longest path wins; its Service selects both Deployments, 9 pods and 1.
        ("shop.example.com/both/1", {}, {STABLE: 0.9, CANARY: 0.1}),
        # An HTTPRoute with weights 3 and 1.
        ("gw.example.com/api/z", {}, {STABLE: 0.75, CANARY: 0.25}),
        ("gw.example.com/old", {}, {"a redirect": 1.0}),
        # A VirtualService with subsets of one Service, 80 to 20.
        ("istio.example.com/", {}, {STABLE: 0.8, CANARY: 0.2}),
        ("http://web/x", {}, {STABLE: 1.0}),
    ],
)
def test_kubernetes(url: str, headers: dict[str, str], expected: dict[str, float]) -> None:
    assert shares(ask("kubernetes", url, **headers)) == expected


def test_a_mirror_gets_copies_beside_the_shares() -> None:
    copies = [w for w in ask("kubernetes", "gw.example.com/api/z").ways if w.mirror]
    assert [(w.at, w.share) for w in copies] == [((CANARY,), 0.5)]
    assert copies[0].begins == "kubernetes.kubernetes_gateway.shop/gw"


def test_what_the_rules_name_is_suggested() -> None:
    found = dict(urls_of(balancers("aws")))
    assert found["GET https://items.example.com/items/id"] == "aws_apigatewayv2_api.items"
    assert found["GET https://www.example.com/api/"] == "aws_route53_record.www"


@pytest.mark.parametrize("platform", ["aws", "azure", "google", "kubernetes", "ansible", "arm"])
def test_every_suggested_url_can_be_followed(platform: str) -> None:
    suggested = urls_of(balancers(platform))
    assert suggested
    for url, address in suggested:
        found = follow(balancers(platform), RequestLine.read(url), [address])
        assert any(not w.answered for w in found.ways), (url, found.problem)


def test_other_ways_to_write_them() -> None:
    """A TCP balancer, a classic one and a REST API; SAM; Kubernetes objects in Terraform."""
    found = shares(ask("aws_more", "tcp://db.example.com:5432"))
    assert found == {"aws_instance.db": 1.0}
    assert shares(ask("aws_more", "http://old.example.com/")) == {"aws_autoscaling_group.web": 1.0}
    assert shares(ask("aws_more", "GET /items/3")) == {"aws_lambda_function.f": 1.0}
    function = "cloudformation.aws_lambda_function.Get"
    assert shares(ask("sam", "GET /items/3")) == shares(ask("sam", "POST /old")) == {function: 1.0}
    web, following = (f"kubernetes_deployment_v1.{n}" for n in ("web", "next"))
    assert shares(ask("kubernetes_terraform", "shop.example.com/a")) == {web: 1.0}
    assert shares(ask("kubernetes_terraform", "shop.example.com/next/a")) == {following: 1.0}
    split = shares(ask("kubernetes_terraform", "gw.example.com/a"))
    assert split == {web: 0.75, following: 0.25}


# The shapes ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "fits", "misses"),
    [
        (Pattern("/api/*", "glob"), ["/api/", "/api/a/b"], ["/api", "/x/api/"]),
        (Pattern("/api", "segments"), ["/api", "/api/a"], ["/apis"]),
        (Pattern("/api", "prefix"), ["/api", "/apis"], ["/ap"]),
        (Pattern("*.foo.com", "label"), ["bar.foo.com"], ["foo.com", "a.b.foo.com"]),
        (Pattern("/a/{id}", "template"), ["/a/1"], ["/a", "/a/1/2"]),
        (Pattern("/a/{rest+}", "template"), ["/a/1", "/a/1/2"], ["/a", "/b/1"]),
        (Pattern("/A/*", "anycase"), ["/a/x"], ["/b/x"]),
        (Pattern("/a.*", "regex"), [], ["/a", "/ab"]),
    ],
)
def test_patterns(pattern: Pattern, fits: list[str], misses: list[str]) -> None:
    assert [v for v in (*fits, *misses) if pattern.fits(v)] == fits


def test_request_lines() -> None:
    line = RequestLine.read("post https://Shop.example.com:8443/a/b?x=1")
    assert (line.method, line.host, line.path, line.port) == (
        "POST",
        "shop.example.com",
        "/a/b",
        8443,
    )
    assert dict(line.query) == {"x": "1"}
    assert RequestLine.read("/a") == RequestLine(path="/a")
    assert RequestLine.read("shop.example.com") == RequestLine(host="shop.example.com")


@pytest.mark.parametrize("text", ["", "FETCH /a", "GET", "ftp://x/a", "https:///a", "GET /a b"])
def test_what_is_no_request_is_refused(text: str) -> None:
    with pytest.raises(RequestLineError):
        RequestLine.read(text)


@given(st.text(max_size=60))
def test_any_text_is_read_or_refused(text: str) -> None:
    with contextlib.suppress(RequestLineError):
        assert RequestLine.read(text).path.startswith("/")


_CHOICE = st.lists(
    st.tuples(st.integers(0, 5), st.integers(0, 2), st.booleans(), st.integers(0, 9)),
    min_size=1, max_size=6,
)  # fmt: skip


@given(_CHOICE, st.booleans(), st.booleans())
def test_shares_always_add_up(
    places: list[tuple[int, int, bool, int]], fails_over: bool, counted: bool
) -> None:
    ways = [
        (Pick("entry", 1.0), Pick(f"place {n}", float(weight), rank, counted, fails_over))
        for n, (weight, rank, _, _) in enumerate(places)
    ]
    alive = [p[2] for p in places]
    found = live_shares(ways, alive, [float(p[3]) for p in places])
    assert sum(found) == pytest.approx(1.0)
    assert all(s >= 0 for s in found)
    weighty = [n for n, p in enumerate(places) if p[0] > 0 and (p[3] > 0 or not counted)]
    if fails_over and any(alive[n] for n in weighty):
        assert all(alive[n] for n, s in enumerate(found) if s > 0)
