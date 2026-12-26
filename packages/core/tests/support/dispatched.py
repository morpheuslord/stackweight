"""Describes the groups of :mod:`support.dispatch_simulator` to the load model."""

from __future__ import annotations

from functools import cache
from typing import Any, Final

import yaml

from stackweight.timeline.dispatch import Algorithm, Dispatch, Health
from stackweight.timeline.model import LoadModel
from stackweight.timeline.steady import ActionLatency, steady_latency, steady_state
from support.dispatch_simulator import Fleet
from support.estimating import resource
from support.modelled import model_from

NAMES: Final[dict[str, Algorithm]] = {
    "random": "random",
    "round_robin": "round_robin",
    "least": "least_requests",
    "two": "two_choices",
    "draws": "two_draws",
    "hash": "hash",
}


def model_for(fleet: Fleet, rate: float, health: Health | None = None, **more: Any) -> LoadModel:
    """Return the load model of a group; ``more`` goes into its dispatch."""
    steps: list[dict[str, Any]] = [{"do": "compute", "time": f"{fleet.work * 1000}ms"}]
    if fleet.pause:
        call = {"do": "call", "to": "service.other", "wait": f"{fleet.pause * 1000}ms"}
        steps.insert(0, {**call, "send": 1, "receive": 1})
    runtime: dict[str, Any] = {
        "target": "aws_instance.web",
        "vcpus": fleet.limit or fleet.cpus,
        "variability": fleet.varies,
        "order": "shared" if fleet.shared else "in_order",
    }
    if fleet.places is not None:
        runtime["concurrency"] = fleet.places
    document = {
        "version": 1,
        "drivers": {"rate": {"kind": "count", "value": rate}},
        "services": {"other": {"kind": "api"}},
        "actions": {
            "get": {"rate": "drivers.rate", "request": {"at": "aws_instance.web", "steps": steps}}
        },
        "runtime": [runtime],
        "clients": {"waits": 0.5, "timeout": "1h"},
    }
    machines = [
        resource(f"aws_instance.web[{i}]", "aws_instance", {"instance_type": "x9.fictional"})
        for i in range(sum(fleet.zones))
    ]
    model, _ = model_from(yaml.safe_dump(document, sort_keys=False), machines)
    model.pools[0].group.dispatch = Dispatch(
        "the test's balancer",
        NAMES[fleet.algorithm],
        fleet.balancers,
        sticky=fleet.session,
        slow_start=fleet.slow_start,
        zones=tuple((str(zone), float(n)) for zone, n in enumerate(fleet.zones)),
        cross_zone=fleet.cross_zone,
        clients=float(fleet.clients),
        health=health,
        **more,
    )
    if fleet.limit:
        for station in model.stations:
            station.order = "sliced"
    return model


def times_of(fleet: Fleet, rate: float) -> ActionLatency:
    """Return the response times that the model gives at ``rate`` requests a second."""
    model = model_for(fleet, rate)
    return steady_latency(model, [rate], "test", steady_state(model, [rate]))[0]


@cache
def breaks_at(fleet: Fleet) -> float:
    """Return the requests a second at which the model says the first instance is full."""
    system = steady_state(model_for(fleet, 1.0), [1.0]).system
    return 1 / max(*system.use, *system.worker_use)


__all__ = ["breaks_at", "model_for", "times_of"]
