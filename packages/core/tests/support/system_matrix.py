"""Matrix 2: the shapes systems have, on every platform, each at a load that tests it.

A case names a system and a load. What comes out is compared with every request played one by one
(:mod:`support.shapes`, :mod:`support.spikes`, :mod:`support.networks`), with arithmetic written
here, or with a message that has to be there. Where a shape has many settings, :func:`_pick` takes
the first random system that fits the name; nobody looked at how the model does on it.
"""

from __future__ import annotations

import math
import shutil
import statistics
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Final

import yaml

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.history.copies import evaluate_copies
from stackweight.history.system import Part, SystemSettings, assemble
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.load.definitions import DefinitionError, compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.models.graph import Edge, EdgeKind
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.schema import LoadProfileDef
from stackweight.timeline.steady import steady_latency, steady_state
from support import shapes, spikes
from support.comparing import compare, compare_spike, counted, counted_spike, evaluator
from support.estimating import resource
from support.kubernetes import STACKS, prices
from support.matrix import Case, Check, close, rules, within
from support.modelled import model_from
from support.networks import Group, Network, Step, figures
from support.scenarios import make_stack
from support.shape_simulator import Counted, Places, Program, World

_LIMIT: Final = 0.15
KNOWN: Final[dict[str, str]] = {
    "event loops with rare heavy requests, 60% full": "waits in order behind work this uneven on "
    "several CPUs are shorter than the approximation says",
    "scaled group, quick metric": "a reading of a small group differs by chance, which starts more",
    "queue, batches of 10, 85%": "a worker takes ten messages at once; the definition can't say so",
    "queue, workers follow its length": "the queue is read by chance just before or after it grew",
    "cache emptied, many keys": "a close miss: the refill is a little slower than played",
    "pods of a quarter CPU, short requests, 70%": "the slowest requests of a small CPU limit",
}
"""Combinations that miss a target, and why; they may pass by chance."""
_FROM: Final = 700_000
"""The first seed of the systems picked here; no other test uses these."""


def _pick(
    draw: Callable[[str, int], Any], kind: str, fits: Callable[[dict[str, Any]], bool]
) -> int:
    for seed in range(_FROM, _FROM + 3000):
        if fits(draw(kind, seed).known):
            return seed
    msg = f"no {kind} fits"
    raise ValueError(msg)


def _off(what: str, off: float, noise: float, limit: float = _LIMIT) -> Check:
    room = limit + noise
    return Check(what, abs(off) <= room, f"{off:+.1%}", f"within {room:.0%}", "simulator")


def shape(
    kind: str, use: float, fits: Callable[[dict[str, Any]], bool], requests: int, runs: int
) -> list[Check]:
    """Compare a steady system of :mod:`support.shapes` with its simulation."""
    data = counted(kind, _pick(shapes.draw, kind, fits), requests, use, runs)
    found = compare(data)
    out: list[Check] = []
    names = shapes.draw(kind, data["seed"]).kinds
    if use <= 0.9:
        for name, offs, noise in zip(names, found.times, found.noise, strict=False):
            for n, figure in ((0, "average"), (2, "95th percentile")):
                out.append(_off(f"{name}: {figure}", offs[n], noise[n]))
    elif found.inside:
        share = statistics.fmean(found.inside)
        out.append(Check("runs inside the range", share >= 0.8 - 1 / len(found.inside),
                         f"{share:.0%} of {len(found.inside)}", "80% or more",
                         "simulator"))  # fmt: skip
    if found.breaks is not None:
        out.append(_off("most it carries", found.breaks, 0.0, 0.10))
    out.append(Check("first limit", bool(found.first), "right" if found.first else "wrong", "right",
                     "simulator"))  # fmt: skip
    if found.errors is not None:
        out.append(close("share that fails when overloaded", found.errors, 0.0, 0.03, "simulator"))
    return out


def spike(kind: str, fits: Callable[[dict[str, Any]], bool], runs: int) -> list[Check]:
    """Compare a system of :mod:`support.spikes` under its spike with its simulation."""
    data = counted_spike(kind, _pick(spikes.draw, kind, fits), max(runs, 2))
    found = compare_spike(data)
    out = [Check("requests fail or not", found.spike["same"] == 1.0,
                 "as played" if found.spike["same"] else "not as played", "as played",
                 "simulator"),
           close("share that fails", found.errors or 0.0, 0.0, 0.02, "simulator")]  # fmt: skip
    tops = [max(r[1]) for r in data["runs"]]
    noise = 2 * statistics.stdev(tops) / len(tops) ** 0.5 / statistics.fmean(tops)
    if "worst" in found.spike:
        out.append(_off("worst average", found.spike["worst"], noise))
        out.append(close("back to normal, s", found.spike["clear"], 0.0, 90, "simulator"))
    if "instances" in found.spike:
        most = statistics.fmean(r[2] for r in data["runs"])
        out.append(close("most instances", found.spike["instances"], 0.0, max(1.0, 0.1 * most),
                         "simulator"))  # fmt: skip
    return out


def network(net: Network, use: float, requests: int, runs: int, edges: Any = ()) -> list[Check]:
    """Compare a chain of services with its simulation, and its limits with arithmetic."""
    rate = use * net.most
    stack = make_stack(net.resources, edges=list(edges))
    load = evaluator().evaluate(
        stack, Scenario(name="x"), compile_definitions(net.text(rate)), with_sweep=False
    ).load  # fmt: skip
    assert load is not None
    entry, top = load.latency[0], load.limits[0]
    out: list[Check] = []
    played = figures([net.play(rate, requests, 50 + n) for n in range(max(runs, 2))])
    if use <= 0.9:
        for name, found in (("average", entry.mean_ms), ("95th percentile", entry.p95_ms)):
            wanted, noise = played[name]
            out.append(within(name, (found or math.inf) / 1000, wanted, _LIMIT, "simulator",
                              _LIMIT * wanted + noise))  # fmt: skip
    first = min(net.fills, key=lambda n: net.fills[n])
    out.append(Check("first limit", top.address.startswith(net.groups[first].address), top.address,
                     net.groups[first].address, "by hand"))  # fmt: skip
    out.append(within("most it carries", (top.holds_until or math.inf) * rate, net.most, 0.01,
                      "by hand"))  # fmt: skip
    return out


def in_order(use: float, spread: float, requests: int, runs: int) -> list[Check]:
    """One event loop: the Pollaczek-Khinchine formula is exact."""
    work = 0.01
    net = Network({"a": Group("aws_instance.a", in_order=True, spread=spread)}, (Step(work, "a"),))
    rate = use / work
    model, _ = model_from(net.text(rate), net.resources)
    entry = steady_latency(model, [rate], "average", steady_state(model, [rate]))[0]
    wanted = work + use * work * (1 + spread**2) / 2 / (1 - use)
    out = [within("average, Pollaczek-Khinchine", (entry.mean_ms or 0) / 1000, wanted, 0.01,
                  "by hand")]  # fmt: skip
    played = figures([net.play(rate, requests, 70 + n) for n in range(max(runs, 2))])
    for name, found in (("average", entry.mean_ms), ("median", entry.p50_ms),
                        ("95th percentile", entry.p95_ms)):  # fmt: skip
        mean, noise = played[name]
        out.append(within(name, (found or 0) / 1000, mean, 0.03, "simulator",
                          0.03 * mean + noise))  # fmt: skip
    return out


def chain(length: int, use: float, requests: int, runs: int) -> list[Check]:
    """Services that call each other one after the other; the third is the busiest."""
    clouds = ("aws_instance", "azurerm_linux_virtual_machine", "google_compute_instance")
    groups = {
        f"s{n}": Group(f"{clouds[n % 3] if length == 4 else clouds[0]}.s{n}", 2, 2.0)
        for n in range(length)
    }
    works = [0.004, 0.006, 0.010, 0.003, 0.008][:length]
    steps = [Step(w, f"s{n}") for n, w in enumerate(works)]
    steps.insert(1, Step(0.02))
    return network(Network(groups, tuple(steps)), use, requests, runs)


def tasks(cores: float, work: float, use: float, requests: int, runs: int) -> list[Check]:
    """Fargate tasks: a CPU size is a limit in slices."""
    service = Group("aws_ecs_service.web", 3, cores, limited=True, attrs={"desired_count": 3})
    net = Network({"web": service}, (Step(work, "web"), Step(0.03)))
    task = resource("aws_ecs_task_definition.web", attrs={"cpu": int(cores * 1024), "memory": 2048})
    edge = Edge(source="aws_ecs_service.web", target=task.address, kind=EdgeKind.REFERENCE,
                attribute="task_definition")  # fmt: skip

    class WithTask(Network):
        @property
        def resources(self) -> list[Any]:
            return [*super().resources, task]

    return network(WithTask(net.groups, net.steps), use, requests, runs, [edge])


CLUSTERS: Final = {
    "EKS": ("eks", "aws", "aws_eks_node_group.general"),
    "GKE": ("gke", "gcp", "google_container_node_pool.general"),
    "AKS": ("aks", "azure", "azurerm_kubernetes_cluster.store"),
}
_FRONT: Final = "kubernetes.kubernetes_deployment.store/frontend"


def cluster(where: str, _requests: int, _runs: int) -> list[Check]:
    """A day on a cluster: pods of 250m that follow 60% of it, nodes that follow the pods.

    A visit takes 80 ms of CPU, so a pod is worth 0.15 / 0.08 = 1.875 visits a second at the
    target: 6 a second at night need 3.2 pods, 60 at the peak 32, which is over the maximum of 30.
    """
    text = yaml.safe_dump({
        "version": 1, "drivers": {"visits": {"kind": "rate", "value": 20, "every": "second"}},
        "actions": {"browse": {"rate": "drivers.visits", "request": {
            "at": _FRONT, "steps": [{"do": "compute", "time": "80ms"}]}}},
    })  # fmt: skip
    day = LoadProfileDef.model_validate({"kind": "day", "peak": 3})
    with tempfile.TemporaryDirectory() as folder:
        root, options = Path(folder) / "stack", ParseOptions()
        source = STACKS / "clouds"
        if where == "own":
            shutil.copytree(source / "base", root)
            choice = {"cloud": "own", "node_cpu": 4, "node_memory_gib": 16, "node_monthly_usd": 30}
            options = ParseOptions(clusters={"": ClusterChoice.model_validate(choice)})
            provider, nodes = "aws", "kubernetes.kubernetes_cluster.cluster#nodes"
        else:
            short, provider, nodes = CLUSTERS[where]
            shutil.copytree(source / "base", root / "k8s" / "base")
            shutil.copytree(source / "overlays" / short, root / "k8s" / "overlays" / short)
            shutil.copytree(source / "terraform" / short, root / "terraform")
        found = Evaluator(
            Catalog.load_builtin(), prices(Path(folder), provider), LibraryBenchmarks.load_builtin()
        ).evaluate(
            parse_stack(root, options),
            Scenario(name="day", load_inputs=LoadInputs(load_profile=day)),
            compile_definitions(text),
            with_sweep=False,
        )
    timeline = found.timeline
    assert timeline is not None
    out = rules(timeline)
    pods = next(p for p in timeline.pools if p.address == _FRONT)
    there = next(p for p in timeline.pools if p.address == nodes)
    out.append(close("fewest pods", min(pods.serving), 4, 0, "by hand"))
    out.append(close("most pods", max(pods.serving), 30, 0, "by hand"))
    if where == "own":
        out.append(close("nodes all day", max(there.serving) - min(there.serving), 0, 0, "by hand"))
    else:
        out.append(Check("nodes grow and shrink", max(there.serving) > there.serving[-1],
                         str(max(there.serving)), "more than at night", "by hand"))  # fmt: skip
    out.append(close("visits that fail", timeline.summary.failed, 0, 0, "by hand"))
    return out


def handed_on(times: int, use: float, requests: int, runs: int) -> list[Check]:
    """One upload that sets off ``times`` jobs, which wait in a queue for four workers."""
    work, places = 0.05, 4
    rate = use * places / work / times
    jobs = rate * times
    at = "aws_instance.w"
    text = yaml.safe_dump({
        "version": 1, "drivers": {},
        "actions": {
            "upload": {"rate": f"{rate:.12f}", "request": {
                "at": "aws_instance.api", "steps": [{"do": "compute", "time": "1ms"}]},
                "then": [{"action": "job", "times": times, "through": "aws_sqs_queue.q"}]},
            "job": {"runs_on": at, "request": {"steps": [{"do": "compute", "time": "50ms"}]}},
        },
        "runtime": [{"target": at, "vcpus": places, "concurrency": places, "order": "shared"},
                    {"target": "aws_instance.api", "vcpus": 4, "order": "shared"}],
        "clients": {"timeout": "1h"},
    })  # fmt: skip
    stack = make_stack([*shapes.machines_named("w", 1), *shapes.machines_named("api", 1),
                        resource("aws_sqs_queue.q")])  # fmt: skip
    load = evaluator().evaluate(stack, Scenario(name="x"), compile_definitions(text),
                                with_sweep=False).load  # fmt: skip
    assert load is not None
    entry = next(e for e in load.latency if e.action == "job")
    top = next(u for u in load.limits if u.address.startswith(at))

    def play(seed: int) -> Counted:
        world = World(seed)
        lasts = requests / jobs
        counted = Counted(begun=0.1 * lasts, seconds=lasts)
        free = Places(world, places)

        def job(born: float) -> Program:
            yield free.ask()
            yield world.sleep(world.draw(work, 1))
            free.leave()
            counted.answered(born, world.now)

        def upload() -> None:
            for _ in range(times):
                world.start(job(world.now))

        world.arrivals(lambda _: rate, rate, 1.1 * lasts, upload)
        world.run(1.1 * lasts)
        return counted

    played = figures([play(90 + n) for n in range(max(runs, 2))])
    out = [
        within("jobs a second", entry.per_s, jobs, 1e-6, "by hand"),
        within("most it carries", (top.holds_until or 0) * use, 1.0, 0.10, "by hand"),
    ]
    for name, found in (("average", entry.mean_ms), ("95th percentile", entry.p95_ms)):
        wanted, noise = played[name]
        out.append(within(name, (found or 0) / 1000, wanted, _LIMIT, "simulator",
                          _LIMIT * wanted + noise))  # fmt: skip
    return out


def circle(length: int) -> list[Check]:
    """Work that comes back to where it began has no end: it is refused by name."""
    names = [f"step{n}" for n in range(length)]
    actions = {
        name: {"runs_on": "aws_instance.w", "ops": {"cpu_ms": 5},
               "then": [{"action": names[(n + 1) % length]}]}
        for n, name in enumerate(names)
    }  # fmt: skip
    actions[names[0]]["rate"] = "1"
    text = yaml.safe_dump({"version": 1, "drivers": {}, "actions": actions})
    try:
        compile_definitions(text)
    except DefinitionError as error:
        said = str(error)
        return [Check("refused", "in a circle" in said and all(n in said for n in names), said,
                      "names the circle", "by hand")]  # fmt: skip
    return [Check("refused", False, "accepted", "an error", "by hand")]


def two_clouds(requests: int, runs: int) -> list[Check]:
    """A front end on AWS that asks a service on Azure and a database on Google Cloud."""
    groups = {
        "web": Group("aws_instance.web", 2, 2.0),
        "score": Group("azurerm_linux_virtual_machine.score", 1, 4.0),
        "store": Group("google_compute_instance.store", 1, 2.0),
    }
    steps = (Step(0.005, "web"), Step(0.03), Step(0.012, "score", 0.5), Step(0.008, "store"))
    return network(Network(groups, steps), 0.8, requests, runs)


def copied(_requests: int, _runs: int) -> list[Check]:
    """A test copy: the live system costs and holds what it does without it."""
    net = Network({"web": Group("aws_instance.web", 2, 2.0)}, (Step(0.01, "web"),))
    live = make_stack(net.resources)
    both = assemble(
        [Part("prod", "prod", live), Part("staging", "staging", live)],
        SystemSettings(roles={"staging": "copy"}),
        lambda: live.created_at,
    )
    defs = compile_definitions(net.text(200))
    alone = evaluator().evaluate(live, Scenario(name="x"), defs, with_sweep=False).load
    beside = evaluator().evaluate(both, Scenario(name="x"), defs, with_sweep=False).load
    copy = next(iter(evaluate_copies(evaluator(), both, Scenario(name="x"), defs)))
    assert alone is not None and beside is not None and copy.evaluation.load is not None
    wanted = 200 * 0.01 / 4
    return [
        within("use of the live servers", beside.limits[0].use_average, wanted, 1e-6, "by hand"),
        within("use of the live servers alone", alone.limits[0].use_average, wanted, 1e-6,
               "by hand"),
        within("use of the copy", copy.evaluation.load.limits[0].use_average, wanted, 1e-6,
               "by hand"),
    ]  # fmt: skip


def cases(requests: int = 40_000, runs: int = 4) -> list[Case]:
    """Return the combinations."""
    out: list[Case] = []

    def add(name: str, expected: str, run: Callable[..., list[Check]], *given: Any) -> None:
        out.append(Case(name, expected, partial(run, *given, requests, runs)))

    def steady(name: str, kind: str, use: float, fits: Callable[[Any], bool]) -> None:
        add(name, "simulator", shape, kind, use, fits)

    def jump(name: str, kind: str, fits: Callable[[Any], bool]) -> None:
        out.append(Case(name, "simulator", partial(spike, kind, fits, runs)))

    one = Network({"a": Group("aws_instance.a")}, (Step(0.01, "a"),))
    four = Network({"a": Group("aws_instance.a", 1, 4.0)}, (Step(0.03, "a"), Step(0.02)))
    add("one server, half full", "simulator, by hand", network, one, 0.5)
    add("one server, 80% full", "simulator, by hand", network, one, 0.8)
    add("one server, 90% full", "simulator, by hand", network, one, 0.9)
    add("one server with four CPUs, 85% full", "simulator, by hand", network, four, 0.85)
    add("one event loop, 80% full", "by hand (Pollaczek-Khinchine)", in_order, 0.8, 1.0)
    add("one event loop with steady work, 60% full", "by hand", in_order, 0.6, 0.5)
    add("one event loop with steady work, 85% full", "by hand", in_order, 0.85, 0.5)
    steady("servers with rare heavy requests, 70% full", "mixed", 0.7, lambda k: k["shared"])
    steady("event loops with rare heavy requests, 60% full", "mixed", 0.6,
           lambda k: not k["shared"])  # fmt: skip

    jump("scaled group, room enough", "group",
         lambda k: k["most"] > 1.3 * k["start"] * k["times"] and k["times"] < 3)  # fmt: skip
    jump("scaled group, maximum too low", "group",
         lambda k: k["most"] < 0.8 * k["start"] * k["times"])  # fmt: skip
    jump("scaled group, late metric", "group", lambda k: k["delay"] > 100 and k["readings"] == 3)
    jump("scaled group, slow start", "group", lambda k: k["ready"] > 160)
    jump("scaled group, quick metric", "group", lambda k: k["delay"] < 20 and k["readings"] == 1)

    plain = {"poison": 0.0, "slow": 0.0}
    steady("queue, single messages, 60%", "workers", 0.6,
           lambda k: k["batch"] == 1 and plain.items() <= k.items())  # fmt: skip
    steady("queue, single messages, 85%", "workers", 0.85,
           lambda k: k["batch"] == 1 and plain.items() <= k.items())  # fmt: skip
    steady("queue, batches of 5, 70%", "workers", 0.7,
           lambda k: k["batch"] == 5 and plain.items() <= k.items())  # fmt: skip
    steady("queue, batches of 10, 50%", "workers", 0.5,
           lambda k: k["batch"] == 10 and plain.items() <= k.items())  # fmt: skip
    steady("queue, batches of 10, 85%", "workers", 0.85,
           lambda k: k["batch"] == 10 and plain.items() <= k.items())  # fmt: skip
    steady("queue, 2% poison messages, 70%", "workers", 0.7,
           lambda k: k["batch"] == 1 and k["poison"] == 0.02 and not k["slow"])  # fmt: skip
    steady("queue, 1% of messages slow, 70%", "workers", 0.7,
           lambda k: k["batch"] == 1 and k["slow"] > 0 and not k["poison"])  # fmt: skip
    steady("queue, batches, poison and slow messages, 80%", "workers", 0.8,
           lambda k: k["batch"] == 10 and k["poison"] > 0 and k["slow"] > 0)  # fmt: skip
    jump("queue, workers follow its length", "backlog", lambda k: k["most"] > k["start"] * 4)
    jump("queue, too few workers allowed", "backlog",
         lambda k: k["most"] <= 0.8 * k["start"] * k["times"])  # fmt: skip

    steady("cache before a database, warm, 60%", "cache", 0.6, lambda k: k["miss"] < 0.3)
    steady("cache before a database, warm, 85%", "cache", 0.85, lambda k: k["miss"] < 0.3)
    jump("cache emptied, database with room", "flushed", lambda k: k["load"] < 0.85)
    jump("cache emptied, few keys", "flushed", lambda k: k["keys"] == 1000 and k["load"] > 1.6)
    jump("cache emptied, many keys", "flushed", lambda k: k["keys"] == 15_000 and k["load"] > 1.8)
    jump("cache emptied, small connection pool", "flushed",
         lambda k: k["connections"] == 20 and k["load"] > 2)  # fmt: skip

    steady("functions, 40% of the limit", "functions", 0.4, lambda _: True)
    steady("functions, 80% of the limit", "functions", 0.8, lambda k: k["limit"] >= 50)
    steady("functions, small limit, 90%", "functions", 0.9, lambda k: k["limit"] == 5)
    steady("functions, long cold starts, 60%", "functions", 0.6, lambda k: k["cold"] > 1.2)

    add("ECS tasks of half a CPU, 60%", "simulator, by hand", tasks, 0.5, 0.01, 0.6)
    add("ECS tasks of a quarter CPU, long requests, 70%", "simulator, by hand", tasks, 0.25, 0.03,
        0.7)  # fmt: skip
    add("ECS tasks of two CPUs, 85%", "simulator, by hand", tasks, 2.0, 0.02, 0.85)

    steady("pods of a quarter CPU, short requests, 70%", "pods", 0.7,
           lambda k: k["limit"] == 0.25 and k["work"] < 0.008)  # fmt: skip
    steady("pods of a quarter CPU, long requests, 70%", "pods", 0.7,
           lambda k: k["limit"] == 0.25 and k["work"] > 0.03)  # fmt: skip
    steady("pods of half a CPU, long requests, 50%", "pods", 0.5,
           lambda k: k["limit"] == 0.5 and k["work"] > 0.03)  # fmt: skip
    steady("pods of two CPUs, 90%", "pods", 0.9, lambda k: k["limit"] == 2.0)
    for where in (*CLUSTERS, "own"):
        name = f"pods on {where}" if where != "own" else "pods on machines of one's own"
        add(f"{name}, autoscaler and nodes, a day", "by hand", cluster, where)
    jump("pods under a spike, room enough", "autoscaled_pods",
         lambda k: k["most"] > 1.4 * k["start"] * k["times"])  # fmt: skip
    jump("pods under a spike, maximum too low", "autoscaled_pods",
         lambda k: k["most"] < 0.9 * k["start"] * k["times"])  # fmt: skip

    def full(k: Any) -> dict[str, float]:
        m = k["machines"]
        return {"api": m * k["cores"] / k["work"], "db": k["db"] / k["query"],
                "pool": m * k["connections"] / k["query"],
                "places": m * k["workers"] / (k["work"] + k["wait"] + k["query"])}  # fmt: skip

    def first(k: Any, name: str) -> bool:
        there = full(k)
        return all(there[name] < 0.7 * v for n, v in there.items() if n != name)

    steady("connection pool, database full first, 80%", "pool", 0.8, lambda k: first(k, "db"))
    steady("connection pool, servers full first, 80%", "pool", 0.8, lambda k: first(k, "api"))
    steady("connection pool, pool full first, 80%", "pool", 0.8, lambda k: first(k, "pool"))
    steady("connection pool, one machine, 60%", "pool", 0.6, lambda k: k["machines"] == 1)

    add("chain of three services, 80%", "simulator, by hand", chain, 3, 0.8)
    add("chain of four services on three clouds, 70%", "simulator, by hand", chain, 4, 0.7)
    add("chain of five services, 90%", "simulator, by hand", chain, 5, 0.9)
    steady("two or three calls side by side, 70%", "fan_out", 0.7, lambda k: len(k["waits"]) <= 3)
    steady("eight calls side by side, 80%", "fan_out", 0.8,
           lambda k: len(k["waits"]) == 8 and k["backend"])  # fmt: skip
    add("one job for each upload, 70%", "simulator, by hand", handed_on, 1, 0.7)
    add("ten jobs for each upload, 70%", "simulator, by hand", handed_on, 10, 0.7)
    add("a hundred jobs for each upload, 50%", "simulator, by hand", handed_on, 100, 0.5)
    for length in (1, 3):
        out.append(Case(f"a circle of {length} in the flow", "refused", partial(circle, length)))

    steady("one read copy, 70%", "replicas", 0.7, lambda k: k["copies"] == 1)
    steady("two read copies, many writes, 80%", "replicas", 0.8,
           lambda k: k["copies"] == 2 and k["writes"] > 0.2)  # fmt: skip
    steady("four read copies, 85%", "replicas", 0.85, lambda k: k["copies"] == 4)
    steady("rate limit, no retries, 80%", "limited", 0.8, lambda k: k["retries"] == 0)
    steady("rate limit, four retries, 80%", "limited", 0.8, lambda k: k["retries"] == 4)
    add("three clouds in one request, 80%", "simulator, by hand", two_clouds)
    add("a test copy beside the live system", "by hand", copied)
    return out
