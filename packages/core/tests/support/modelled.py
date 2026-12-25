"""Describe a system to the simulator and to the load model at once, and run both."""

from __future__ import annotations

from collections.abc import Sequence

import yaml

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadEngine
from stackweight.load.trace import TraceStore
from stackweight.timeline.build import build_model
from stackweight.timeline.model import LoadModel
from support.estimating import MemoryPrices, resource
from support.request_simulator import Machines, Pause, System, Work
from support.scenarios import make_stack


def definitions_of(
    system: System, rate: float, clients: dict | None = None, runtime: dict | None = None
) -> str:
    """Write the definition file of a simulated system."""
    front = system.front or next(iter(system.groups))
    actions = {}
    for n, (share, steps) in enumerate(system.route):
        lines = []
        for step in steps:
            if isinstance(step, Pause):
                line = {"do": "call", "to": "service.other", "wait": f"{step.mean * 1000}ms"}
                lines.append({**line, "send": 1, "receive": 1})
            else:
                line = {"do": "compute", "time": f"{step.mean * 1000}ms"}
                if step.group != front:
                    line["to"] = f"aws_instance.{step.group}"
                lines.append(line)
        actions[f"kind{n}"] = {
            "rate": f"drivers.rate * {share}",
            "request": {"at": f"aws_instance.{front}", "steps": lines},
        }
    entries = []
    for name, group in system.groups.items():
        cvs = {
            s.cv
            for _, steps in system.route
            for s in steps
            if isinstance(s, Work) and s.group == name
        }
        entry = {
            "target": f"aws_instance.{name}",
            "vcpus": group.servers,
            "variability": max(cvs, default=1.0),
            "order": "shared" if group.shared else "in_order",
        }
        if group.workers is not None:
            entry["concurrency"] = group.workers
        if group.connections is not None:
            towards, most = group.connections
            entry["connections"] = [{"to": f"aws_instance.{towards}", "per_instance": most}]
        entries.append({**entry, **(runtime or {}).get(name, {})})
    waits = {s.cv for _, steps in system.route for s in steps if isinstance(s, Pause)}
    document = {
        "version": 1,
        "drivers": {"rate": {"kind": "count", "value": rate}},
        "services": {"other": {"kind": "api"}},
        "actions": actions,
        "runtime": entries,
        "clients": {"waits": max(waits, default=0.5), "timeout": "1h", **(clients or {})},
    }
    return yaml.safe_dump(document, sort_keys=False)


def model_from(
    text: str, resources: Sequence, prices: MemoryPrices | None = None
) -> tuple[LoadModel, CompiledDefinitions]:
    """Build the load model of some resources under a definition file."""
    catalog = Catalog.load_builtin()
    defs = compile_definitions(text)
    from stackweight.graph.services import with_services

    graph = with_services(
        build_graph(make_stack(list(resources)), catalog), defs.doc.services, catalog
    )
    engine = LoadEngine(catalog, LibraryBenchmarks.load_builtin(), prices or MemoryPrices())
    routed, _ = engine.route(graph, defs, LoadInputs(), frozenset(), TraceStore())
    rates = engine.action_rates(defs, LoadInputs())
    return build_model(
        graph, defs, routed, rates, engine.benchmarks, prices or MemoryPrices()
    ), defs


def model_of(
    system: System, rate: float, clients: dict | None = None, runtime: dict | None = None
) -> LoadModel:
    """Build the load model of a simulated system at ``rate`` requests a second."""
    resources = [
        resource(f"aws_instance.{name}[{i}]", "aws_instance", {"instance_type": "x9.fictional"})
        for name, group in system.groups.items()
        for i in range(group.count)
    ]
    return model_from(definitions_of(system, rate, clients, runtime), resources)[0]


__all__ = ["Machines", "definitions_of", "model_from", "model_of"]
