"""Matrix 6: which group and which instance gets a request.

Groups of the usual size (eight requests a second an instance) behind balancers that weigh,
route by path, take turns, count requests, keep clients, warm new instances up or keep a zone's
share in the zone.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Final

import yaml

from support import scaling_code as code
from support.autoscalers import Tracking, Window
from support.fleet import Balancer
from support.matrix import Check, within
from support.matrix_checks import evaluate
from support.scaling_scenes import Flow, Part, Played, Scene, parsed
from support.scenes_machines import (
    ALB,
    ASG,
    M6I,
    RISE,
    UP,
    USUAL,
    definition,
    machines,
    worst_minutes,
)
from support.scenes_pods import PODS, WEB, workload

__all__ = ["scenes"]

FLAT: Final = ((0.0, 1.0), (3600.0, 1.0))
_CPU: Final = (Tracking("cpu", 50),)
_THROUGH: Final = {"path": ["aws_lb.shop"]}


def _behind(targets: str = "", *, kind: str = "application", **group: Any) -> code.Files:
    """Return the usual group behind a balancer whose target group has these settings."""
    return {
        "infra/main.tf": code.group(
            group.pop("policies", "") + code.balancer(kind=kind, targets=targets),
            inside=code.behind(),
            **group,
        )
    }


def _url(urls: dict[str, tuple[str, float]], targets: list[Any], usual: float) -> dict[str, Any]:
    """Return actions that say what they ask for; the rules of the balancer say who answers."""
    base = definition(ASG, usual)
    base["actions"] = {
        name: {"rate": f"drivers.rate * {share}", "request": {
            "url": url, "steps": [{"do": "compute", "time": "250ms"}]}}
        for name, (url, share) in urls.items()
    }  # fmt: skip
    base["runtime"] = [{**base["runtime"][0], "target": t} for t in targets]
    return base


def _forward(weights: dict[str, int]) -> str:
    groups = "".join(
        f"""
      target_group {{
        arn    = aws_lb_target_group.{name}.arn
        weight = {weight}
      }}"""
        for name, weight in weights.items()
    )
    return f"""
  default_action {{
    type = "forward"
    forward {{{groups}
    }}
  }}"""


def _two(names: tuple[str, str], policies: str, **balancer: Any) -> code.Files:
    text = "".join(
        code.group(
            code.tracking("ASGAverageCPUUtilization", 50, f"track_{name}", name),
            name=name, inside=code.behind(name), provider=n == 0,
        )
        for n, name in enumerate(names)
    )  # fmt: skip
    return {"infra/main.tf": text + code.balancer(names=names, **balancer) + policies}


def _routes() -> list[Scene]:
    blue, green = "aws_autoscaling_group.blue", "aws_autoscaling_group.green"
    canary = _two(("blue", "green"), "", listener=_forward({"blue": 90, "green": 10}))
    paths = _two(("blue", "green"), """
resource "aws_lb_listener_rule" "api" {
  listener_arn = aws_lb_listener.shop.arn
  priority     = 10
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.green.arn
  }
  condition {
    path_pattern { values = ["/api/*"] }
  }
}
""")  # fmt: skip
    health = {"balancer": Balancer("round_robin", 2, checks_every=30)}
    old, new = (machines(_CPU, address=a, given=health) for a in (blue, green))
    route = """
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {name: shop, namespace: shop}
spec:
  gatewayClassName: traefik
  listeners: [{name: http, port: 80, protocol: HTTP}]
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {name: shop, namespace: shop}
spec:
  parentRefs: [{name: shop}]
  hostnames: [shop.example.com]
  rules:
    - backendRefs:
        - {name: web, port: 80, weight: 80}
        - {name: next, port: 80, weight: 20}
"""
    beta = "kubernetes.kubernetes_deployment.shop/next"
    # The Gateway listens on port 80 alone, so nothing would answer a request by https.
    split = _url({"go": ("GET http://shop.example.com/", 1.0)}, [WEB, beta], 4.0)
    split["actions"]["go"]["request"]["steps"][0]["time"] = "100ms"
    for entry in split["runtime"]:
        entry["ready_after"] = 20
    return [
        Scene(
            "ALB, weights 90 and 10", "5.76 and 0.64 a second: 6 and 2 instances at four times it",
            canary, _url({"go": ("GET /", 1.0)}, [blue, green], USUAL), USUAL, RISE, (old, new),
            flows=(Flow("go", ((0, 0.9), (1, 0.1))),), fixed=ALB, open_rule=True,
        ),
        Scene(
            "ALB, a path for another group", "a quarter asks for /api/: 5 and 2 instances",
            paths, _url({"page": ("GET /", 0.75), "api": ("GET /api/cart", 0.25)}, [blue, green],
                        USUAL),
            USUAL, RISE, (old, new),
            flows=(Flow("page", ((0, 1.0),), 0.75), Flow("api", ((1, 1.0),), 0.25)), fixed=ALB,
            open_rule=True,
        ),
        Scene(
            "Gateway API, weights 80 and 20", "19.2 and 4.8 a second: 7 and 2 pods",
            {f"k8s/{n}.yaml": text for n, text in enumerate((
                code.deployment(), code.service(), code.hpa(), code.deployment("next"),
                code.service("next"), code.hpa(name="next"), route))},
            split, 4.0, PODS, (workload(), workload(address=beta)),
            # Only chance adds a third pod to the second group: in 24 runs after 12 to 25 minutes,
            # and in a third of them never. Three runs say nothing about when.
            flows=(Flow("go", ((0, 0.8), (1, 0.2))),), reading=30, runs=12,
        ),
    ]  # fmt: skip


def _algorithms() -> list[Scene]:
    def group(how: str, nodes: int = 2) -> Part:
        return machines((), least=4, most=4, given={"balancer": Balancer(how, nodes)})

    busy = 27.2  # 85% of four instances
    out = [
        Scene(
            f"ALB, {name}", "four instances, 85% busy",
            _behind(f'load_balancing_algorithm_type = "{name}"', least=4, most=4),
            definition(ASG, busy, request=_THROUGH), busy, FLAT, (group(how),), fixed=ALB,
        )
        for name, how in (("round_robin", "round_robin"),
                          ("least_outstanding_requests", "least_requests"))
    ]  # fmt: skip
    pods = code.deployment(replicas=4)
    out.append(
        Scene(
            "Service, any pod at random", "four pods, 80% busy",
            {"k8s/web.yaml": pods, "k8s/service.yaml": code.service()},
            definition(WEB, 32, work=0.1, ready=20), 32, FLAT,
            (dataclasses.replace(workload(least=4, given={"count": 4}), scaler=None),),
        )
    )  # fmt: skip
    return out


def _joining() -> list[Scene]:
    track = code.tracking("ASGAverageCPUUtilization", 50)
    sticky = """stickiness {
    type            = "lb_cookie"
    cookie_duration = 600
  }"""
    checks = """health_check {
    interval            = 300
    healthy_threshold   = 10
    unhealthy_threshold = 2
  }"""
    path = definition(ASG, request=_THROUGH)

    # What the code can't say: how many clients there are.
    clients = definition(ASG, request=_THROUGH)
    clients["runtime"][0]["balancing"] = {"clients": 400}

    def group(balancer: Balancer) -> Part:
        return machines(_CPU, given={"balancer": balancer})

    waits = definition(
        ASG, request=_THROUGH, steps=({"do": "call", "to": "service.partner", "wait": "60s"},),
        services={"partner": {"kind": "api", "description": "Holds the request for a minute"}},
        waiting=2000,
    )  # fmt: skip
    drains = Balancer("round_robin", 2, checks_every=30, drain=30.0)
    return [
        Scene(
            "ALB, clients that stay with their instance",
            "a client stays as long as its session lasts, so new instances fill up slowly",
            _behind(sticky, policies=track), clients, USUAL, UP,
            (group(Balancer("round_robin", 2, sticky=600, checks_every=30)),), fixed=ALB,
            open_rule=True,
        ),
        Scene(
            "ALB, slow start of five minutes", "a new instance's share grows from nothing",
            _behind("slow_start = 300", policies=track), path, USUAL, UP,
            (group(Balancer("round_robin", 2, slow_start=300, checks_every=30)),), fixed=ALB,
            open_rule=True,
        ),
        Scene(
            "ALB, a health check every five minutes",
            "one good check lets a new instance in, two and a half minutes later on average",
            _behind(checks, policies=track), path, USUAL, UP,
            (group(Balancer("round_robin", 2, checks_every=300)),), fixed=ALB, open_rule=True,
        ),
        Scene(
            "ALB, requests longer than the drain time",
            "scaling in cuts requests of a minute after 30 s",
            _behind("deregistration_delay = 30", least=7,
                    # Without the other one the group would have been at 2 since the day before.
                    policies=code.scheduled("less", "30 0 * * *", 2, 10, 2)
                    + code.scheduled("more", "0 12 * * *", 7, 10, 7)),
            waits, USUAL, FLAT,
            (machines((), least=7, windows=(Window(1800.0, least=2, most=10, count=2),),
                      given={"wait": 60.0, "waiting": 2000, "balancer": drains}),),
            fixed=ALB, more=worst_minutes,
        ),
    ]  # fmt: skip


def _zones(scene: Scene, _stack: object, _found: object, _stages: Played) -> list[Check]:
    """The zone with one instance gets half: it is full at 16 a second, not at 24."""
    text = {k: v for k, v in scene.definition.items() if k != "load_profile"}
    load = evaluate(parsed(scene), yaml.safe_dump(text)).load
    assert load is not None
    most = (load.limits[0].holds_until or 0.0) * scene.usual
    return [within("most it carries, a second", most, 16.0, 0.10, "by hand")]


def _uneven() -> list[Scene]:
    given = {"count": 3, "zones": ("a", "b"), "places": ("a", "a", "b"),
             "balancer": Balancer("random", 2, cross_zone=False)}  # fmt: skip
    return [
        Scene(
            "NLB without cross-zone, three instances in two zones",
            "one instance gets half: 81% busy, the others 41%",
            _behind(kind="network", least=3, most=3), definition(ASG, 13, request=_THROUGH), 13,
            FLAT, (machines((), least=3, most=3, given=given),), fixed=(ALB[0], ALB[1]),
            more=_zones,
        ),
    ]  # fmt: skip


def _compared(scene: Scene, _stack: object, found: Any, _stages: Played) -> list[Check]:
    """The same code with the values of dev: one instance, a third of the price."""
    dev = evaluate(parsed(dataclasses.replace(scene, env="dev"))).estimate.totals.total_usd
    prod = evaluate(parsed(scene)).estimate.totals.total_usd
    return [
        within("dev at rest, $ a month", float(dev), 730 * M6I, 0.001, "by hand"),
        within("prod at rest, $ a month", float(prod), 3 * 730 * M6I, 0.001, "by hand"),
    ]


def _environments() -> list[Scene]:
    text = """
variable "least" { type = number }
variable "most" { type = number }
""" + code.group(code.tracking("ASGAverageCPUUtilization", 50), least="var.least",
                 most="var.most")  # fmt: skip
    files = {
        "infra/main.tf": text,
        "infra/prod.tfvars": "least = 3\nmost = 10\n",
        "infra/dev.tfvars": "least = 1\nmost = 2\n",
    }
    return [
        Scene(
            "Two environments of the same code", "prod has 3 to 10 instances, dev 1 or 2",
            files, definition(ASG, 9.6), 9.6, RISE, (machines(_CPU, least=3),), env="prod",
            open_rule=True, more=_compared,
        ),
    ]  # fmt: skip


def scenes() -> list[Scene]:
    """Return every scene about where requests go."""
    return [*_routes(), *_algorithms(), *_joining(), *_uneven(), *_environments()]
