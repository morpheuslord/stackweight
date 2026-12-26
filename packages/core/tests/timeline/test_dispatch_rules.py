"""How requests are handed out to a group, read from each platform's code."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from support.estimating import resource
from support.kubernetes import graph
from support.scenarios import make_stack

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.dispatch import Dispatch
from stackweight.timeline.dispatch_rules import dispatch_of, with_balancing
from stackweight.timeline.links import Links
from stackweight.timeline.schema import BalancingDef

CATALOG = Catalog.load_builtin()


def links_of(*items: Resource, uses: list[tuple[str, str]]) -> Links:
    edges = [Edge(source=a, target=b, kind=EdgeKind.REFERENCE, attribute=None) for a, b in uses]
    return Links(build_graph(make_stack(list(items), edges=edges), CATALOG))


def read(address: str, links: Links, count: float = 4) -> Dispatch:
    found = dispatch_of([address], links, count)
    assert found is not None
    return found


WEB = "aws_autoscaling_group.web"
GROUP, LISTENER, BALANCER = "aws_lb_target_group.web", "aws_lb_listener.http", "aws_lb.front"
SUBNETS = [
    resource(f"aws_subnet.{zone}", attrs={"availability_zone": f"eu-west-1{zone}"})
    for zone in "abc"
]


def behind_a_balancer(
    group: dict[str, Any] | None = None, balancer: dict[str, Any] | None = None, zones: str = "ab"
) -> Links:
    chosen = [s for s in SUBNETS if s.address[-1] in zones]
    return links_of(
        resource(WEB, attrs={"min_size": 2}),
        resource(GROUP, attrs={"protocol": "HTTP", **(group or {})}),
        resource(LISTENER, attrs={"port": 80}),
        resource(BALANCER, attrs={"name": "front", **(balancer or {})}),
        *chosen,
        uses=[
            (WEB, GROUP),
            (LISTENER, GROUP),
            (LISTENER, BALANCER),
            *((WEB, s.address) for s in chosen),
            *((BALANCER, s.address) for s in chosen),
        ],
    )


def test_an_application_load_balancer_goes_round_by_default() -> None:
    found = read(WEB, behind_a_balancer(), 5)
    assert (found.name, found.algorithm) == ("application load balancer", "round_robin")
    assert found.balancers == 2, "one node in each of its zones"
    assert found.cross_zone
    assert found.zones == (("eu-west-1a", 3.0), ("eu-west-1b", 2.0))
    assert found.drain == 300
    assert found.health is not None
    assert (found.health.every, found.health.fails_after, found.health.joins_after) == (30, 2, 5)
    assert found.health.notices == pytest.approx(50), "between 30 and 60 seconds, and a timeout"
    assert found.health.admits_new == 15, "a new target needs a single good check"
    assert found.source == GROUP
    assert not found.unread


def test_the_settings_of_a_target_group() -> None:
    found = read(
        WEB,
        behind_a_balancer(
            {
                "load_balancing_algorithm_type": "least_outstanding_requests",
                "deregistration_delay": 20,
                "stickiness": [{"type": "lb_cookie", "enabled": True, "cookie_duration": 120}],
                "load_balancing_cross_zone_enabled": "false",
                "health_check": [{"interval": 10, "unhealthy_threshold": 3, "timeout": 2}],
            }
        ),
    )
    assert (found.algorithm, found.sticky, found.drain) == ("least_requests", 120, 20)
    assert not found.cross_zone
    assert found.health is not None
    assert (found.health.every, found.health.fails_after, found.health.timeout) == (10, 3, 2)


def test_the_same_settings_as_a_list_of_attributes() -> None:
    """CloudFormation, the CDK and SAM give them as keys and values."""
    found = read(
        WEB,
        behind_a_balancer(
            {
                "attributes": {
                    "load_balancing.algorithm.type": "round_robin",
                    "slow_start.duration_seconds": "60",
                    "deregistration_delay.timeout_seconds": "30",
                    "stickiness.enabled": "true",
                    "stickiness.lb_cookie.duration_seconds": "300",
                }
            }
        ),
    )
    assert (found.slow_start, found.drain, found.sticky) == (60, 30, 300)


def test_an_unknown_algorithm_is_named() -> None:
    found = read(WEB, behind_a_balancer({"load_balancing_algorithm_type": "fastest"}))
    assert found.algorithm == "random"
    assert found.unread[0].what == "the algorithm fastest"


def test_instances_of_several_sizes_are_named() -> None:
    chosen = [{"instance_type": "m6i.large"}, {"instance_type": "m6i.2xlarge"}]
    policy = [{"launch_template": [{"override": chosen}]}]
    links = links_of(
        resource(WEB, attrs={"min_size": 2, "mixed_instances_policy": policy}),
        resource(GROUP, attrs={"protocol": "HTTP"}),
        uses=[(WEB, GROUP)],
    )
    assert read(WEB, links).unread[0].what == "instances of 2 sizes (2xlarge, large)"


def test_a_network_load_balancer_keeps_to_its_zone() -> None:
    links = behind_a_balancer({"protocol": "TCP"}, {"load_balancer_type": "network"}, "abc")
    found = read(WEB, links, 4)
    assert (found.name, found.algorithm, found.cross_zone) == (
        "network load balancer",
        "random",
        False,
    )
    assert [n for _, n in found.zones] == [2, 1, 1]
    over = {"load_balancer_type": "network", "enable_cross_zone_load_balancing": True}
    assert read(WEB, behind_a_balancer({"protocol": "TCP"}, over)).cross_zone
    sticky = {"protocol": "TCP", "stickiness": [{"type": "source_ip", "enabled": True}]}
    assert read(WEB, behind_a_balancer(sticky, over)).algorithm == "hash"


def test_a_classic_load_balancer_looks_at_http_requests() -> None:
    elb = {"listener": [{"lb_protocol": "http"}], "connection_draining": True}
    links = links_of(
        resource(WEB, attrs={"min_size": 2}),
        resource("aws_elb.old", attrs=elb),
        uses=[(WEB, "aws_elb.old")],
    )
    found = read(WEB, links)
    assert (found.algorithm, found.drain) == ("least_requests", 300)
    assert found.health is not None
    assert found.health.joins_after == 10


@pytest.mark.parametrize(
    ("settings", "algorithm"),
    [({}, "round_robin"), ({"locality_lb_policy": "LEAST_REQUEST"}, "two_draws"),
     ({"session_affinity": "CLIENT_IP"}, "hash"),
     ({"locality_lb_policy": "RANDOM"}, "random")],
)  # fmt: skip
def test_a_google_backend_service(settings: dict[str, Any], algorithm: str) -> None:
    group = "google_compute_region_instance_group_manager.web"
    links = links_of(
        resource(group, attrs={"target_size": 3, "distribution_policy_zones": ["a", "b", "c"]}),
        resource("google_compute_backend_service.web", attrs={"protocol": "HTTP", **settings}),
        resource("google_compute_health_check.web", attrs={"check_interval_sec": 10}),
        uses=[
            ("google_compute_backend_service.web", group),
            ("google_compute_backend_service.web", "google_compute_health_check.web"),
        ],
    )
    found = read(group, links, 3)
    assert found.algorithm == algorithm
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (10, 2)
    assert found.zones == (("a", 1.0), ("b", 1.0), ("c", 1.0))


@pytest.mark.parametrize(
    ("affinity", "algorithm", "sticky"),
    [("CLIENT_IP_NO_DESTINATION", "hash", 600), ("CLIENT_IP_PROTO", "hash", 600),
     ("CLIENT_IP_PORT_PROTO", "random", 0), ("NONE", "random", 0)],
)  # fmt: skip
def test_a_google_network_load_balancer(affinity: str, algorithm: str, sticky: float) -> None:
    """A client stays unless its port is a part of what is hashed."""
    group = "google_compute_region_instance_group_manager.web"
    service = "google_compute_region_backend_service.web"
    attrs = {
        "protocol": "TCP",
        "load_balancing_scheme": "INTERNAL",
        "session_affinity": affinity,
    }
    links = links_of(
        resource(group, attrs={"target_size": 3}),
        resource(service, attrs=attrs),
        uses=[(service, group)],
    )
    found = read(group, links, 3)
    assert (found.name, found.algorithm) == ("Google network load balancer", algorithm)
    assert found.sticky == sticky


SET = "azurerm_linux_virtual_machine_scale_set.web"


@pytest.mark.parametrize("name", ["number_of_probes", "probe_threshold"])
def test_an_azure_load_balancer(name: str) -> None:
    links = links_of(
        resource(SET, attrs={"instances": 2}),
        resource("azurerm_lb_backend_address_pool.web", attrs={"name": "web"}),
        resource("azurerm_lb_rule.http", attrs={"load_distribution": "SourceIP"}),
        resource("azurerm_lb_probe.http", attrs={"interval_in_seconds": 5, name: 3}),
        uses=[
            (SET, "azurerm_lb_backend_address_pool.web"),
            ("azurerm_lb_rule.http", "azurerm_lb_backend_address_pool.web"),
            ("azurerm_lb_rule.http", "azurerm_lb_probe.http"),
        ],
    )
    found = read(SET, links, 2)
    assert (found.name, found.algorithm) == ("Azure Load Balancer", "hash")
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (5, 3)


def test_an_application_gateway() -> None:
    gateway = {
        "sku": [{"name": "Standard_v2", "tier": "Standard_v2", "capacity": 3}],
        "backend_http_settings": [
            {
                "cookie_based_affinity": "Enabled",
                "connection_draining": [{"enabled": True, "drain_timeout_sec": 90}],
            }
        ],
    }
    links = links_of(
        resource(SET, attrs={"instances": 2}),
        resource("azurerm_application_gateway.front", attrs=gateway),
        uses=[(SET, "azurerm_application_gateway.front")],
    )
    found = read(SET, links, 2)
    assert (found.algorithm, found.balancers, found.drain) == ("round_robin", 3, 90)
    assert found.sticky == 600, "as long as a client is taken to come"
    assert found.health is not None
    assert found.health.fails_after == 3


# Kubernetes ---------------------------------------------------------------------------------------

DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: api}
spec:
  replicas: 4
  selector: {matchLabels: {app: api}}
  template:
    metadata: {labels: {app: api}}
    spec:
      terminationGracePeriodSeconds: 45
      containers:
        - name: api
          image: api:1
          readinessProbe: {httpGet: {path: /, port: 80}, periodSeconds: 5, failureThreshold: 2}
"""
CALLS = """image: web:1
          env: [{name: API, value: 'api:80'}]"""
CALLER = (
    DEPLOYMENT.replace("name: api}", "name: web}")
    .replace("app: api", "app: web")
    .replace("image: api:1", CALLS)
)

type Cluster = Callable[..., Links]


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    def made(*texts: str) -> Links:
        (tmp_path / "all.yaml").write_text("\n---\n".join(texts))
        return Links(graph(tmp_path))

    return made


def service(extra: str = "", ports: str = "[{port: 80}]") -> str:
    return (
        "apiVersion: v1\nkind: Service\nmetadata: {name: api}\n"
        f"spec:\n  selector: {{app: api}}\n  ports: {ports}\n{extra}"
    )


def ingress(kind: str, notes: str = "{}") -> str:
    return (
        "apiVersion: networking.k8s.io/v1\nkind: Ingress\n"
        f"metadata: {{name: front, annotations: {notes}}}\n"
        f"spec:\n  ingressClassName: {kind}\n  rules:\n    - http:\n        paths:\n"
        "          - {path: /, backend: {service: {name: api, port: {number: 80}}}}\n"
    )


API = "kubernetes.kubernetes_deployment.default/api"


def test_a_service_picks_a_pod_at_random(cluster: Cluster) -> None:
    found = read(API, cluster(DEPLOYMENT, service()))
    assert (found.name, found.algorithm, found.sticky) == ("Kubernetes Service", "random", 0)
    assert found.drain == 45
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (5, 2)


def test_client_ip_affinity(cluster: Cluster) -> None:
    text = (
        "  sessionAffinity: ClientIP\n  sessionAffinityConfig: {clientIP: {timeoutSeconds: 120}}\n"
    )
    found = read(API, cluster(DEPLOYMENT, service(text)))
    assert (found.algorithm, found.sticky) == ("hash", 120)


def test_grpc_keeps_one_connection_per_caller(cluster: Cluster) -> None:
    ports = "[{name: grpc, port: 80}]"
    found = read(API, cluster(DEPLOYMENT, CALLER, service(ports=ports)))
    assert found.clients == 4
    assert found.sticky > 3600


def test_a_mesh_looks_at_two_pods(cluster: Cluster) -> None:
    meshed = DEPLOYMENT.replace(
        "labels: {app: api}}\n    spec",
        "labels: {app: api}, annotations: {linkerd.io/inject: enabled}}\n    spec",
    )
    found = read(API, cluster(meshed, service(ports="[{name: grpc, port: 80}]")))
    assert (found.name, found.algorithm, found.sticky) == ("Linkerd", "two_choices", 0)


def test_istio_may_draw_the_same_pod_twice(cluster: Cluster) -> None:
    """Envoy takes the better of two draws from all pods (``unweightedHostPickNChoices``)."""
    meshed = DEPLOYMENT.replace(
        "labels: {app: api}}\n    spec",
        'labels: {app: api, sidecar.istio.io/inject: "true"}}\n    spec',
    )
    found = read(API, cluster(meshed, service(ports="[{name: http, port: 80}]")))
    assert (found.name, found.algorithm) == ("Istio", "two_draws")


@pytest.mark.parametrize(
    ("policy", "algorithm", "sticky"),
    [
        ("{}", "two_draws", 0),
        ("{simple: ROUND_ROBIN}", "round_robin", 0),
        ("{simple: RANDOM}", "random", 0),
        ("{consistentHash: {httpHeaderName: x-user}}", "hash", 600),
        ("{consistentHash: {httpCookie: {name: u, ttl: 120s}}}", "hash", 120),
    ],
)
def test_a_destination_rule_says_how_istio_picks(
    cluster: Cluster, policy: str, algorithm: str, sticky: float
) -> None:
    meshed = DEPLOYMENT.replace(
        "metadata: {labels: {app: api}}",
        "metadata: {labels: {app: api, sidecar.istio.io/inject: 'true'}}",
    )
    rule = (
        "apiVersion: networking.istio.io/v1\nkind: DestinationRule\nmetadata: {name: api}\n"
        "spec: {host: %s, trafficPolicy: {loadBalancer: %s}}"
    )
    for host in ("api", "api.default.svc.cluster.local"):
        found = read(API, cluster(meshed, service(), rule % (host, policy)))
        assert (found.name, found.algorithm, found.sticky) == ("Istio", algorithm, sticky)
    other = read(API, cluster(meshed, service(), rule % ("api.other", policy)))
    assert other.algorithm == "two_draws"


@pytest.mark.parametrize(
    ("notes", "algorithm", "sticky"),
    [
        ("{}", "round_robin", 0),
        ("{nginx.ingress.kubernetes.io/load-balance: ewma}", "two_choices", 0),
        ("{nginx.ingress.kubernetes.io/upstream-hash-by: $remote_addr}", "hash", 600),
        ("{nginx.ingress.kubernetes.io/affinity: cookie}", "round_robin", 600),
        ("{nginx.ingress.kubernetes.io/service-upstream: 'true'}", "random", 0),
    ],
)
def test_ingress_nginx(cluster: Cluster, notes: str, algorithm: str, sticky: float) -> None:
    found = read(API, cluster(DEPLOYMENT, service(), ingress("nginx", notes)))
    assert (found.algorithm, found.sticky) == (algorithm, sticky)
    assert found.source == "kubernetes.kubernetes_ingress.default/front"


def test_an_ingress_of_an_application_load_balancer(cluster: Cluster) -> None:
    by_node = read(API, cluster(DEPLOYMENT, service(), ingress("alb")))
    assert by_node.algorithm == "random", "the node passes it on to any pod"
    notes = (
        "{alb.ingress.kubernetes.io/target-type: ip, "
        "alb.ingress.kubernetes.io/target-group-attributes: "
        "'deregistration_delay.timeout_seconds=20, "
        "load_balancing.algorithm.type=least_outstanding_requests'}"
    )
    to_pods = read(API, cluster(DEPLOYMENT, service(), ingress("alb", notes)))
    assert (to_pods.algorithm, to_pods.drain) == ("least_requests", 20)


ROUTE = """
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {name: front}
spec: {gatewayClassName: %s, listeners: [{name: http, port: 80, protocol: HTTP}]}
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {name: api}
spec: {parentRefs: [{name: front}], rules: [{backendRefs: [{name: api, port: 80}]}]}
"""


def test_a_route_is_handed_out_by_its_gateway(cluster: Cluster) -> None:
    known = read(API, cluster(DEPLOYMENT, service(), ROUTE % "traefik"))
    assert (known.name, known.algorithm) == ("gateway (traefik)", "round_robin")
    other = read(API, cluster(DEPLOYMENT, service(), ROUTE % "eg"))
    assert (other.name, other.algorithm) == ("gateway", "random")
    assert other.unread[0].what == "the gateway controller eg"


def test_what_a_service_says_that_cannot_be_followed_is_named(cluster: Cluster) -> None:
    links = cluster(DEPLOYMENT, service("  trafficDistribution: PreferClose\n"))
    found = read(API, links)
    assert found.unread[0].what == "trafficDistribution: PreferClose"
    given = BalancingDef.model_validate({"zones": {"a": 3, "b": 1}, "cross_zone": False})
    told = with_balancing(found, given, 4)
    assert told.zones == (("a", 3.0), ("b", 1.0))
    assert not told.unread


def test_a_definition_says_what_the_code_does_not() -> None:
    given = BalancingDef.model_validate(
        {"algorithm": "least_requests", "sticky": "10m", "health": {"every": "2s"}}
    )
    told = with_balancing(None, given, 4)
    assert (told.algorithm, told.sticky) == ("least_requests", 600)
    assert told.health is not None
    assert told.health.every == 2
    kept = with_balancing(read(WEB, behind_a_balancer()), given, 4)
    assert kept.source == GROUP
    assert kept.health is not None
    assert (kept.health.every, kept.health.fails_after) == (2, 2)


def test_nothing_before_a_group_is_nothing() -> None:
    links = links_of(resource(WEB, attrs={"min_size": 2}), uses=[])
    assert dispatch_of([WEB], links, 2) is None
