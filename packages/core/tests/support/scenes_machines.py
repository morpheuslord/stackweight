"""Matrix 6: groups of machines and tasks that scale on AWS, Google and Azure.

The usual group: two instances of two CPUs, 250 ms of work a request, so an instance is full at
eight requests a second. 6.4 a second are 40% of two. Four times as many need
``25.6 / (8 x 50%) = 6.4``, so seven, at a target of 50%, and eight times 60% of that at 70%.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Any, Final

from support import scaling_code as code
from support.autoscalers import (
    AwsGroup,
    AzureAutoscale,
    AzureProfile,
    AzureRule,
    GoogleGroup,
    Simple,
    Steps,
    Tracking,
    Window,
)
from support.fleet import Balancer, Fleet
from support.matrix import Check, close
from support.scaling_scenes import Part, Played, Scene, Stage
from support.shape_simulator import World

__all__ = ["ASG", "RISE", "definition", "fleet", "machines", "scenes", "worst_minutes"]

ASG: Final = "aws_autoscaling_group.web"
CFN: Final = "cloudformation.aws_autoscaling_group.Web"
CDK: Final = "cdk.aws_autoscaling_group.Shop/Web"
ECS: Final = "aws_ecs_service.web"
MIG: Final = "google_compute_instance_group_manager.web"
ARM: Final = "arm.azurerm_linux_virtual_machine_scale_set.web"
BICEP: Final = "bicep.azurerm_linux_virtual_machine_scale_set.web"
VMSS: Final = "azurerm_linux_virtual_machine_scale_set.web"

M6I: Final = 0.101 + 8 * 0.0912 / 730
"""m6i.large in Mumbai with the 8 GB disk that an image brings, an hour."""
TASK: Final = 0.04048 + 2 * 0.004445
"""One vCPU and 2 GB of Fargate in N. Virginia."""
E2: Final = 2 * 0.02181159 + 8 * 0.00292353 + 10 * 0.1 / 730
"""e2-standard-2 in Iowa with 10 GB of balanced disk."""
D2S: Final = 0.096 + 19.71 / 730
"""Standard_D2s_v5 in East US with a 128 GB premium disk (P10)."""
ALB: Final = (0.0239, 0.0239 + 0.008 * 2.5)
"""An hour of a balancer in Mumbai, with up to two and a half capacity units."""

WORK: Final = 0.25
USUAL: Final = 6.4
READY: Final = 90.0
RISE: Final = ((0.0, 1.0), (900.0, 1.0), (1200.0, 4.0), (3300.0, 4.0), (3600.0, 1.0), (5760.0, 1.0))
"""Fifteen minutes as usual, five to rise to four times as much, 35 there, and back."""
UP: Final = ((0.0, 1.0), (900.0, 1.0), (1200.0, 4.0), (4320.0, 4.0))
"""The same without the way back."""
HOUR: Final = 3600.0
MORNING: Final = ((0.0, 1.0), (8 * HOUR, 1.0), (8 * HOUR + 300, 5.5), (9 * HOUR, 5.5),
                  (9 * HOUR + 300, 1.0), (11 * HOUR, 1.0))  # fmt: skip
"""From midnight to eleven, with a peak from eight to nine. One request a second of a second of work
is a quarter of two instances, and 5.5 need six of them at 50%."""


def definition(
    at: str,
    usual: float = USUAL,
    *,
    work: float = WORK,
    ready: float = READY,
    waiting: int = 50,
    steps: tuple[dict[str, Any], ...] = (),
    **more: Any,
) -> dict[str, Any]:
    """Return the definition of one action at one group."""
    # A name without a dot is a type: a playbook names its resources after its tasks.
    target = at if "." in at else {"type": at}
    request = {
        "at": target,
        "steps": [{"do": "compute", "time": f"{1000 * work:.6g}ms"}, *steps],
        **more.pop("request", {}),
    }
    return {
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": usual, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "request": request}},
        "runtime": [{"target": target, "queue_limit": waiting, "ready_after": ready}],
        # Nobody gives up: the simulated clients don't either.
        "clients": {"timeout": "10m", "waits": 0.5},
        **more,
    }


def fleet(world: World, **given: Any) -> Fleet:
    """Return the usual group."""
    usual: dict[str, Any] = {
        "count": 2, "cores": 2, "work": WORK, "ready_after": READY, "zones": ("a", "b"),
    }  # fmt: skip
    return Fleet(world, **{**usual, **given})


def machines(
    rules: tuple[Tracking | Steps | Simple, ...],
    *,
    address: str = ASG,
    price: float | None = M6I,
    least: int = 2,
    most: int = 10,
    given: dict[str, Any] | None = None,
    **scaling: Any,
) -> Part:
    """Return the usual group with rules of CloudWatch."""
    scaling = {"warm_up": 300.0, **scaling}

    def scaler(fleet_: Fleet, slow: bool) -> AwsGroup:
        return AwsGroup(fleet_, least, most, rules, one_by_one=slow, **scaling)

    make = partial(fleet, **{"count": least, **(given or {})})
    return Part(address, make, scaler, price)


_CPU: Final = (Tracking("cpu", 50),)
_VARIABLES: Final = """
variable "min_size" { default = 1 }
variable "max_size" { default = 1 }
variable "cpu_target" { default = 90 }
"""


def _terraform(
    least: int = 2, most: int = 10, target: int = 50, policies: str | None = None, **more: Any
) -> code.Files:
    """Return the group with the values of prod in a file that Terraform doesn't load by itself."""
    text = _VARIABLES + code.group(
        code.tracking("ASGAverageCPUUtilization", "var.cpu_target")
        if policies is None
        else policies,
        least="var.min_size", most="var.max_size", **more,
    )  # fmt: skip
    values = f"min_size = {least}\nmax_size = {most}\ncpu_target = {target}\n"
    dev = "min_size = 1\nmax_size = 2\ncpu_target = 80\n"
    return {"infra/main.tf": text, "infra/prod.tfvars": values, "infra/dev.tfvars": dev}


def worst_minutes(
    scene: Scene, _stack: object, found: Any, stages: Played, within_: float = 0.03
) -> list[Check]:
    """Compare the worst three minutes of failures, which an average over the run would hide."""
    size = 180.0
    parts = int(scene.lasts / size)

    def shares(stage: Stage) -> list[float]:
        came, lost = [0] * parts, [0] * parts
        for fleet_ in stage.fleets:
            for t in fleet_.served.came_at:
                came[min(int(t / size), parts - 1)] += 1
            for t in fleet_.served.failed_at:
                lost[min(int(t / size), parts - 1)] += 1
        return [a / b if b else 0.0 for a, b in zip(lost, came, strict=True)]

    every = [shares(s) for s in stages]
    each = [sum(run[n] for run in every) / len(every) for n in range(parts)]
    timeline = found.timeline
    action = timeline.actions[0]
    came, lost = [0.0] * parts, [0.0] * parts
    for t, offered, errors in zip(
        timeline.times_s, action.offered_per_s, action.error_rate, strict=True
    ):
        n = min(int(t / size), parts - 1)
        came[n] += offered
        lost[n] += offered * errors
    model = [a / b if b else 0.0 for a, b in zip(lost, came, strict=True)]
    worst = max(each)
    return [close("worst three minutes of failures", max(model), worst,
                  max(within_, 0.15 * worst), "simulator")]  # fmt: skip


def _aws_tracking() -> list[Scene]:
    cpu_policy = {"Track": code.tracking_resource("ASGAverageCPUUtilization", 50)}
    body = 1_000_000
    usual = machines(_CPU)
    seven = "7 instances at the top, 2 again at the end"
    network = definition(ASG, request={"body": body})
    return [
        Scene(
            "ASG, CPU target, Terraform with prod.tfvars", seven, _terraform(), definition(ASG),
            USUAL, RISE, (usual,), env="prod", open_rule=True,
        ),
        Scene(
            "ASG, CPU target, CloudFormation with parameters", seven,
            code.with_parameters(code.group_template(cpu_policy), "prod",
                                 {"MinSize": 2, "MaxSize": 10}),
            definition(CFN), USUAL, RISE, (machines(_CPU, address=CFN),), env="prod",
            open_rule=True,
        ),
        Scene(
            "ASG, CPU target, CDK", seven,
            code.cdk(code.group_template(cpu_policy, parameters=False)),
            definition(CDK), USUAL, RISE, (machines(_CPU, address=CDK),), open_rule=True,
        ),
        Scene(
            "ASG, CPU target, Ansible with group_vars", seven,
            {"infra/site.yml": code.ansible_group(),
             "infra/inventories/prod/hosts.yml": "all: {hosts: {localhost: {}}}\n",
             "infra/inventories/prod/group_vars/all.yml": "web_min: 2\nweb_max: 10\n",
             "infra/inventories/dev/hosts.yml": "all: {hosts: {localhost: {}}}\n",
             "infra/inventories/dev/group_vars/all.yml": "web_min: 1\nweb_max: 1\n"},
            definition("aws_autoscaling_group"), USUAL, RISE,
            (machines(_CPU, address="aws_autoscaling_group"),), env="prod", open_rule=True,
        ),
        Scene(
            "ASG, requests per target", "240 a minute each: 7 instances",
            {"infra/main.tf": code.group(
                code.tracking("ALBRequestCountPerTarget", 240) + code.balancer(),
                inside=code.behind())},
            definition(ASG, request={"path": ["aws_lb.shop"]}), USUAL, RISE,
            (machines((Tracking("requests", 240),), given={"balancer": Balancer(
                "round_robin", 2, checks_every=30)}),),
            fixed=ALB, open_rule=True,
        ),
        Scene(
            "ASG, network in, CloudFormation", "1 MB a request, 240 MB a minute each: 7",
            {"infra/web.json": code.group_template(
                {"Track": code.tracking_resource("ASGAverageNetworkIn", 240 * body)},
                parameters=False)},
            network | {"actions": {"go": {"rate": "drivers.rate", "request": {
                **network["actions"]["go"]["request"], "at": CFN}}},
                "runtime": [{**network["runtime"][0], "target": CFN}]},
            USUAL, RISE,
            (machines((Tracking("network", 240 * body),), address=CFN, bytes_each=body),),
            open_rule=True,
        ),
        Scene(
            "ASG, two targets at once", "CPU at 70% asks for 5, requests at 180 a minute for 9",
            {"infra/main.tf": code.group(
                code.tracking("ASGAverageCPUUtilization", 70, "cpu")
                + code.tracking("ALBRequestCountPerTarget", 180, "requests") + code.balancer(),
                inside=code.behind(), least=3)},
            definition(ASG, request={"path": ["aws_lb.shop"]}), USUAL, RISE,
            (machines((Tracking("cpu", 70), Tracking("requests", 180)), least=3, given={
                "balancer": Balancer("round_robin", 2, checks_every=30)}),),
            fixed=ALB, open_rule=True,
        ),
        Scene(
            "ASG, maximum too low, tfvars", "3 instances do 24 of 32 a second",
            _terraform(most=3), definition(ASG), USUAL,
            ((0, 1), (900, 1), (1200, 5), (3300, 5), (3600, 1), (5760, 1)),
            (machines(_CPU, most=3),), env="prod", first=ASG, open_rule=True,
        ),
        Scene(
            "ASG, minimum too low for a spike", "2 instances do 16 of 38 a second until more serve",
            _terraform(most=12), definition(ASG), USUAL,
            ((0, 1), (900, 1), (910, 6), (2880, 6)), (machines(_CPU, most=12),), env="prod",
            first=ASG, more=worst_minutes, open_rule=True,
        ),
        Scene(
            "ASG, scale in while the load falls", "from 7 to 2, not before 15 minutes under target",
            {"infra/main.tf": code.group(code.tracking("ASGAverageCPUUtilization", 50)).replace(
                "desired_capacity          = 2", "desired_capacity          = 7")},
            definition(ASG), USUAL, ((0, 4), (900, 4), (2700, 1), (7200, 1)),
            (machines(_CPU, given={"count": 7}),), open_rule=True,
        ),
    ]  # fmt: skip


def _aws_other() -> list[Scene]:
    steps = ((60.0, 1.0), (75.0, 2.0), (90.0, 4.0))
    lines = (Steps("cpu", steps, 30),)
    flat = ((0.0, 1.0), (7200.0, 1.0))
    night = {"infra/main.tf": code.group(
        code.scheduled("morning", "30 7 * * *", 7, 10, 7)
        + code.scheduled("later", "30 9 * * *", 2, 10, 2))}  # fmt: skip
    both = code.group_template({
        "Track": code.tracking_resource("ASGAverageCPUUtilization", 50),
        "Morning": {"Type": "AWS::AutoScaling::ScheduledAction", "Properties": {
            "AutoScalingGroupName": {"Ref": "Web"}, "Recurrence": "30 7 * * *",
            "TimeZone": "Etc/UTC", "MinSize": 4, "MaxSize": 10}},
        "Later": {"Type": "AWS::AutoScaling::ScheduledAction", "Properties": {
            "AutoScalingGroupName": {"Ref": "Web"}, "Recurrence": "0 9 * * *",
            "TimeZone": "Etc/UTC", "MinSize": 2, "MaxSize": 10}},
    }, parameters=False)  # fmt: skip
    slow = {"work": 1.0}
    morning = definition(ASG, 1.0, work=1.0)
    pool = """warm_pool {
    pool_state                  = "Running"
    min_size                    = 4
    max_group_prepared_capacity = 6
  }
  """
    ahead = """
resource "aws_autoscaling_policy" "ahead" {
  name                   = "ahead"
  autoscaling_group_name = aws_autoscaling_group.web.name
  policy_type            = "PredictiveScaling"
  predictive_scaling_configuration {
    mode                   = "ForecastAndScale"
    scheduling_buffer_time = 300
    metric_specification {
      target_value = 50
      predefined_metric_pair_specification { predefined_metric_type = "ASGCPUUtilization" }
    }
  }
}
"""
    plateau = ((0.0, 1.0), (8 * HOUR, 1.0), (8 * HOUR + 60, 4.5), (12 * HOUR, 4.5),
               (12 * HOUR + 60, 1.0), (24 * HOUR, 1.0))  # fmt: skip

    def forecast(now: float) -> int:
        """AWS forecasts hours, and starts what the next one needs five minutes before it."""
        hour = int((now + 300) / HOUR) % 24
        return max(2, math.ceil((4.5 if 8 <= hour < 12 else 1) / (2 * 0.5) - 1e-9))

    return [
        Scene(
            "ASG, three steps", "by the step the CPU is in, until it is under 60%",
            {"infra/main.tf": code.group(code.step_policies(steps, 30))}, definition(ASG), USUAL,
            RISE, (machines(lines),),
        ),
        Scene(
            "ASG, steps that flap", "60% on two, 40% on three: it goes back and forth",
            {"infra/web.json": code.group_template(code.step_resources(), parameters=False)},
            definition(CFN, 9.6), 9.6, flat,
            (machines((Steps("cpu", ((55.0, 1.0),), 45),), address=CFN),), before=3600,
        ),
        Scene(
            "ASG, simple scaling with a cooldown", "2 at a time, 5 minutes apart",
            {"infra/main.tf": code.group(code.simple_policies(60, 2, 30, 300))}, definition(ASG),
            USUAL, RISE, (machines((Simple("cpu", 60, 2, 30),)),),
        ),
        Scene(
            "ASG, schedule before the morning peak", "7 from 7:30 to 9:30, 2 otherwise, no failure",
            night, morning, 1.0, MORNING,
            (machines((), given=slow, windows=(
                Window(7.5 * HOUR, least=7, most=10, count=7),
                Window(9.5 * HOUR, least=2, most=10, count=2))),),
        ),
        Scene(
            "ASG, schedule and tracking, CloudFormation", "4 from 7:30, 6 once the peak needs them",
            {"infra/web.json": both}, definition(CFN, 1.0, work=1.0), 1.0, MORNING,
            (machines(_CPU, address=CFN, given=slow, windows=(
                Window(7.5 * HOUR, least=4, most=10), Window(9 * HOUR, least=2, most=10))),),
            open_rule=True,
        ),
        Scene(
            "ASG, warm pool of running instances", "4 of the 5 more join at once",
            {"infra/main.tf": code.group(code.tracking("ASGAverageCPUUtilization", 50),
                                         inside=pool)},
            definition(ASG, ready=300), USUAL, UP,
            (machines(_CPU, warm=(4, 1.0), given={"ready_after": 300.0}),),
            fixed=(4 * M6I, 4 * M6I), open_rule=True,
        ),
        Scene(
            "ASG, predictive scaling", "5 serve before 8:00, when the load comes",
            {"infra/main.tf": code.group(ahead + code.tracking("ASGAverageCPUUtilization", 50))},
            definition(ASG, 1.0, work=1.0), 1.0, plateau,
            (machines(_CPU, given=slow, forecast=forecast),), open_rule=True, reading=300.0,
            repeats=True,
        ),
    ]  # fmt: skip


def _failures() -> list[Scene]:
    health = """
  health_check {
    interval            = 10
    unhealthy_threshold = 3
    healthy_threshold   = 2
  }"""
    lines = {"infra/main.tf": code.group(code.balancer(targets=health), least=4, most=8,
                                         inside=code.behind()
                                         + 'health_check_type = "ELB"\n  ')}  # fmt: skip
    checks = Balancer("round_robin", 2, checks_every=10, fails_after=3)
    path = {"path": ["aws_lb.shop"]}
    flat = ((0.0, 1.0), (3600.0, 1.0))

    def loses(which: Callable[[Fleet], list[Any]], at: float = 1200.0) -> Callable[[Stage], None]:
        def happens(stage: Stage) -> None:
            group = stage.fleets[0]
            stage.world.at(at, lambda: group.lose(which(group), group.launch))

        return happens

    mixed = """
  mixed_instances_policy {
    instances_distribution {
      on_demand_base_capacity                  = 2
      on_demand_percentage_above_base_capacity = 0
      spot_allocation_strategy                 = "price-capacity-optimized"
    }
    launch_template {
      launch_template_specification { launch_template_id = aws_launch_template.web.id }
    }
  }"""
    return [
        Scene(
            "ASG, one of four instances dies", "a quarter fails until three checks did, then none",
            lines, definition(ASG, 16, request=path), 16, flat,
            (machines((), least=4, most=8, given={"balancer": checks}),), fixed=ALB,
            events=({"target": ASG, "at": 1200, "lasts": 140, "capacity": 0.75},),
            happens=loses(lambda g: g.known[:1]), more=worst_minutes,
        ),
        Scene(
            "ASG, a zone is gone",
            "half fails until three checks did, then two are full until two more serve",
            lines, definition(ASG, 14, request=path), 14, flat,
            (machines((), least=4, most=8, given={"balancer": checks}),), fixed=ALB,
            events=({"target": ASG, "at": 1200, "lasts": 1200, "zone": "ap-south-1a"},),
            happens=loses(lambda g: [m for m in g.known if m.zone == "a"]), more=worst_minutes,
        ),
        Scene(
            "ASG, spot instances taken back", "2 of the 4 spot instances of 6 go and come back",
            {"infra/main.tf": code.group(least=6, launch=mixed)}, definition(ASG, 24), 24, flat,
            (machines((), least=6, price=None, given={
                "spot": 4 / 6, "balancer": Balancer()}),),
            events=({"target": ASG, "at": 1200, "interrupt": "50%"},),
            happens=loses(lambda g: [m for m in g.known if m.spot][:2]),
        ),
    ]  # fmt: skip


def _tasks() -> list[Scene]:
    work = 0.125

    def tasks(metric: str, target: float, address: str = ECS, **more: Any) -> Part:
        given = {"cores": 1, "quota": 1.0, "host_cores": 2, "work": work, "ready_after": 60.0}
        return machines((Tracking(metric, target),), address=address, price=TASK, given=given,
                        warm_up=0.0, cooldown_out=240.0, cooldown_in=300.0,
                        **more)  # fmt: skip

    cpu = code.ecs_policy("ECSServiceAverageCPUUtilization", 50)
    plan = (code.ecs_scheduled("morning", 7, 30, 4, 10)
            + code.ecs_scheduled("later", 9, 30, 2, 10))  # fmt: skip
    slow = tasks("cpu", 50, windows=(
        Window(7.5 * HOUR, least=4, most=10), Window(9.5 * HOUR, least=2, most=10)))  # fmt: skip
    return [
        Scene(
            "ECS on Fargate, CPU target", "7 tasks at the top",
            {"infra/main.tf": code.fargate(cpu)},
            definition(ECS, work=work, ready=60), USUAL, RISE, (tasks("cpu", 50),), open_rule=True,
        ),
        Scene(
            "ECS on Fargate, schedule and CPU target", "4 tasks from 7:30, 6 at the peak",
            {"infra/main.tf": code.fargate(cpu + plan)}, definition(ECS, 1.0, work=0.5, ready=60),
            1.0, MORNING,
            (Part(ECS, partial(fleet, cores=1, quota=1.0, host_cores=2, work=0.5, ready_after=60.0),
                  slow.scaler, TASK),),
            open_rule=True,
        ),
    ]  # fmt: skip


def _google() -> list[Scene]:
    def migs(given: dict[str, Any] | None = None, **scaling: Any) -> Part:
        def scaler(fleet_: Fleet, _slow: bool) -> GoogleGroup:
            return GoogleGroup(fleet_, **{"least": 2, "most": 10, "target": 0.5,
                                          "initializes": 90.0, **scaling})  # fmt: skip

        made = partial(fleet, **{"zones": ("a",), "ready_after": 60.0, **(given or {})})
        return Part(MIG, made, scaler, E2)

    plan = """
    cpu_utilization { target = 0.5 }
    scaling_schedules {
      name                  = "morning"
      min_required_replicas = 4
      schedule              = "30 7 * * *"
      time_zone             = "Etc/UTC"
      duration_sec          = 7200
    }"""
    backend = """
resource "google_compute_health_check" "web" {
  name = "web"
  http_health_check { port = 8080 }
}
resource "google_compute_backend_service" "web" {
  name                  = "web"
  protocol              = "HTTP"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  health_checks         = [google_compute_health_check.web.id]
  backend {
    group                 = google_compute_instance_group_manager.web.instance_group
    balancing_mode        = "RATE"
    max_rate_per_instance = 8
    capacity_scaler       = 1.0
  }
}
resource "google_compute_url_map" "web" {
  name            = "web"
  default_service = google_compute_backend_service.web.id
}
resource "google_compute_target_http_proxy" "web" {
  name    = "web"
  url_map = google_compute_url_map.web.id
}
resource "google_compute_global_forwarding_rule" "web" {
  name                  = "web"
  target                = google_compute_target_http_proxy.web.id
  port_range            = "80"
  load_balancing_scheme = "EXTERNAL_MANAGED"
}
"""
    cpu = "cpu_utilization { target = 0.5 }"
    at = definition(MIG, ready=60)
    return [
        Scene(
            "MIG, CPU target", "7 instances, 2 again ten minutes after the peak",
            {"infra/main.tf": code.mig(cpu)}, at, USUAL, RISE, (migs(),),
        ),
        Scene(
            "MIG, CPU target, Ansible", "the same as in Terraform",
            {"infra/site.yml": code.ansible_mig()},
            definition("google_compute_instance_group_manager", ready=60), USUAL, RISE,
            (replace(migs(), address="google_compute_instance_group_manager"),),
        ),
        Scene(
            "MIG, use of the balancer's rate", "half of 8 a second each: 7 instances",
            {"infra/main.tf": code.mig("load_balancing_utilization { target = 0.5 }",
                                       more=backend)},
            at, USUAL, RISE, (migs(rate_each=8.0),), fixed=(0.025, 0.045),
        ),
        Scene(
            "MIG, schedule and CPU target", "4 from 7:30 to 9:30, 6 at the peak",
            {"infra/main.tf": code.mig(plan)}, definition(MIG, 1.0, work=1.0, ready=60), 1.0,
            MORNING, (migs({"work": 1.0}, windows=(Window(7.5 * HOUR, 9.5 * HOUR, least=4),)),),
        ),
    ]  # fmt: skip


def _azure() -> list[Scene]:
    def sets(*profiles: AzureProfile, at: str = VMSS, **given: Any) -> Part:
        return Part(at, partial(fleet, **{"zones": ("a",), **given}),
                    lambda f, _slow: AzureAutoscale(f, profiles), D2S)  # fmt: skip

    def of(rules: tuple[tuple[str, bool, float, int], ...], least: int = 2) -> AzureProfile:
        named = tuple(AzureRule("network" if m.startswith("Net") else "cpu", o, t, n)
                      for m, o, t, n in rules)  # fmt: skip
        return AzureProfile(least, 10, least, named)

    cpu = "Percentage CPU"
    usual = ((cpu, True, 70.0, 2), (cpu, False, 30.0, 1))
    narrow = ((cpu, True, 60.0, 1), (cpu, False, 50.0, 1))
    day = AzureProfile(6, 10, 6, of(usual).rules, ((7.5 * HOUR, 9.5 * HOUR),))
    # A fifth over the usual 192 MB a minute, or chance alone passes it within the hour.
    two = (*usual, ("Network In Total", True, 230e6, 3), ("Network In Total", False, 60e6, 1))
    body = 1_000_000

    def both(fleet_: Fleet, _slow: bool) -> AzureAutoscale:
        scaler = AzureAutoscale(fleet_, (of(two),))
        begin = scaler.begin

        def with_bytes() -> None:
            begin()
            scaler.meters["network"].bytes_each = body

        scaler.begin = with_bytes  # type: ignore[method-assign]
        return scaler

    return [
        Scene(
            "Scale set, one profile, Terraform", "2 more every 5 minutes over 70%",
            {"infra/main.tf": code.scale_set(usual)}, definition(VMSS), USUAL, RISE,
            (sets(of(usual)),),
        ),
        Scene(
            "Scale set, one profile, ARM with parameters", "the same as in Terraform",
            code.scale_set_arm(usual), definition(ARM), USUAL, RISE, (sets(of(usual), at=ARM),),
            env="prod",
        ),
        Scene(
            "Scale set, a profile for the morning, Bicep", "6 from 7:30 to 9:30",
            code.bicep_scale_set(usual, morning=(7, 9)), definition(BICEP, 1.0, work=1.0), 1.0,
            MORNING, (sets(day, of(usual), at=BICEP, work=1.0),), env="prod",
        ),
        Scene(
            "Scale set, two metrics, Bicep", "out when CPU or network says so, in when both do",
            code.bicep_scale_set(two), definition(BICEP, request={"body": body}), USUAL, RISE,
            (Part(BICEP, partial(fleet, zones=("a",)), both, D2S),), env="prod",
        ),
        Scene(
            "Scale set, stopped from flapping, ARM",
            "3 are 47% busy; 2 would be 70%, over the rule to add, so 3 stay",
            code.scale_set_arm(narrow), definition(ARM, 11.2), 11.2,
            ((0.0, 1.0), (5760.0, 1.0)), (sets(of(narrow), at=ARM),), env="prod", before=3600,
        ),
    ]  # fmt: skip


def scenes() -> list[Scene]:
    """Return every scene with machines or tasks."""
    return [*_aws_tracking(), *_aws_other(), *_failures(), *_tasks(), *_google(), *_azure()]
