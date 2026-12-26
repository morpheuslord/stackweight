"""Chains of services on any platform, described once and given to both: the simulator plays it,
Stackweight works it out.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any

import yaml

from stackweight.models.resource import Resource
from support.estimating import resource
from support.shape_simulator import Counted, Cpu, Places, Program, World
from support.shapes import document, milliseconds

__all__ = ["Group", "Network", "Step"]

_NODE: int = 8


@dataclass(frozen=True)
class Group:
    """Equal instances behind a balancer.

    Attributes:
        address: The resource, without its number.
        count: Instances.
        cores: CPUs of one.
        limited: The CPUs are a container's limit, enforced in slices of 100 ms.
        in_order: Requests take turns instead of sharing the CPU.
        spread: Standard deviation of the CPU time over its average.
        attrs: What the code says.
    """

    address: str
    count: int = 1
    cores: float = 1.0
    limited: bool = False
    in_order: bool = False
    spread: float = 1.0
    attrs: dict[str, Any] = field(default_factory=dict)

    @property
    def resources(self) -> list[Resource]:
        kind = self.address.partition(".")[0]
        if self.limited:
            return [resource(self.address, kind, dict(self.attrs))]
        return [resource(f"{self.address}[{n}]", kind, dict(self.attrs)) for n in range(self.count)]


@dataclass(frozen=True)
class Step:
    """CPU time at a group, or a wait for somebody outside when ``at`` is None."""

    seconds: float
    at: str | None = None
    share: float = 1.0


@dataclass(frozen=True)
class Network:
    """Groups and the steps every request takes, the first one at the group that answers."""

    groups: dict[str, Group]
    steps: tuple[Step, ...]

    @property
    def most(self) -> float:
        """Requests a second at which the first group is full."""
        return min(self.fills.values())

    @property
    def fills(self) -> dict[str, float]:
        """Requests a second at which each group is full, by hand."""
        need = {
            name: sum(s.seconds * s.share for s in self.steps if s.at == name)
            for name in self.groups
        }
        return {n: g.count * g.cores / need[n] for n, g in self.groups.items() if need[n] > 0}

    def text(self, rate: float) -> str:
        """Return the definition file."""
        front = self.steps[0].at or next(iter(self.groups))
        steps: list[dict[str, Any]] = []
        for s in self.steps:
            if s.at is None:
                steps.append({"do": "call", "to": "service.other", "send": 1, "receive": 1,
                              "wait": milliseconds(s.seconds), "share": s.share})  # fmt: skip
            else:
                step = {"do": "compute", "time": milliseconds(s.seconds), "share": s.share}
                steps.append(step if s.at == front else {**step, "to": self.groups[s.at].address})
        runtime = [
            {"target": g.address, "order": "in_order" if g.in_order else "shared",
             "variability": g.spread} | ({} if g.limited else {"vcpus": g.cores})
            for g in self.groups.values()
        ]  # fmt: skip
        at = self.groups[front].address
        return yaml.safe_dump(
            document({"go": {"rate": str(rate), "request": {"at": at, "steps": steps}}}, runtime),
            sort_keys=False,
        )

    @property
    def resources(self) -> list[Resource]:
        return [r for g in self.groups.values() for r in g.resources]

    def play(self, rate: float, requests: int, seed: int) -> Counted:
        """Play it request by request."""
        world = World(seed)
        lasts = requests / rate
        counted = Counted(begun=0.15 * lasts, seconds=lasts)
        cpus = {
            n: [
                Cpu(world, _NODE, g.cores * 0.1) if g.limited else Cpu(world, g.cores)
                for _ in range(g.count)
            ]
            for n, g in self.groups.items()
        }
        lines = {
            n: [Places(world, g.cores) for _ in range(g.count)]
            for n, g in self.groups.items() if g.in_order
        }  # fmt: skip

        def request() -> Program:
            born = world.now
            for s in self.steps:
                if s.share < 1 and world.random.random() >= s.share:
                    continue
                if s.at is None:
                    yield world.sleep(world.draw(s.seconds, 0.5))
                    continue
                group = self.groups[s.at]
                n = world.random.randrange(group.count)
                took = world.draw(s.seconds, group.spread)
                if group.in_order:
                    yield lines[s.at][n].ask()
                    yield world.sleep(took)
                    lines[s.at][n].leave()
                else:
                    yield cpus[s.at][n].work(took)
            counted.answered(born, world.now)

        until = counted.begun + lasts
        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        world.run(until)
        return counted


def figures(runs: list[Counted]) -> dict[str, tuple[float, float]]:
    """Return the average, median and 95th percentile, each with two standard errors."""
    out: dict[str, tuple[float, float]] = {}
    for name, level in (("average", None), ("median", 0.5), ("95th percentile", 0.95)):
        found = [r.mean if level is None else r.quantile(level) for r in runs]
        noise = 2 * statistics.stdev(found) / len(found) ** 0.5 if len(found) > 1 else 0.0
        out[name] = (statistics.fmean(found), noise)
    return out
