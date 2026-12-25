"""Load tests that others published with their whole setup, described to Stackweight.

Two sources give enough to repeat them: Rolia, Casale, Krishnamurthy, Dawson and Kraft,
"Predictive modelling of SAP ERP applications: challenges and solutions" (ValueTools 2009),
tables 1 and 2, and NGINX's own test of its web server by number of CPUs. What a page does not
say is assumed here, and the accuracy page lists it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import yaml

from stackweight.timeline.steady import steady_latency, steady_state
from support.modelled import model_from
from support.shapes import document, machines_named, milliseconds

__all__ = ["ERP", "NGINX", "ErpPoint", "erp_time_ms", "nginx_most"]

ERP_PAGE: Final = "https://www.doc.ic.ac.uk/~gcasale/content/pdfs/valuetools09erp.pdf"
NGINX_PAGE: Final = (
    "https://blog.nginx.org/blog/testing-the-performance-of-nginx-and-nginx-plus-web-servers"
)


@dataclass(frozen=True)
class ErpPoint:
    """One run: an application server with two CPUs, and users who think for 10 s.

    Attributes:
        processes: Dialog processes: requests worked on at once.
        users: Users at once.
        measured_ms: The average response time of a dialog step.
        cpu: Use of the two CPUs.
        demand_ms: CPU time of a dialog step, an update, a second update and the database's part.
        done: Dialog steps, updates and second updates in the run.
        lasted_s: Length of the run.
        off: How far the model is off, as the accuracy page states.
    """

    processes: int
    users: int
    measured_ms: float
    cpu: float
    demand_ms: tuple[float, float, float, float]
    done: tuple[int, int, int]
    lasted_s: float
    off: float


ERP: Final = (
    ErpPoint(6, 10, 142.12, 0.08, (119.08, 44.11, 30.06, 7.48), (2522, 669, 169), 2516, 0.004),
    ErpPoint(6, 50, 151.77, 0.36, (108.72, 39.21, 25.52, 5.62), (12433, 3299, 822), 2400, -0.036),
    ErpPoint(6, 75, 157.15, 0.49, (99.98, 35.80, 22.71, 5.00), (18610, 4943, 1235), 2400, -0.018),
    ErpPoint(6, 100, 165.36, 0.60, (91.04, 32.62, 20.51, 4.40), (24812, 6588, 1646), 2400, 0.006),
    ErpPoint(6, 150, 209.62, 0.76, (78.07, 29.61, 18.56, 3.81), (35933, 9544, 2378), 2400, 0.033),
    ErpPoint(6, 175, 293.11, 0.84, (74.08, 28.76, 18.34, 3.45), (42537, 11251, 2806), 2401, -0.056),
    ErpPoint(3, 10, 142.08, 0.08, (119.82, 47.92, 32.98, 6.05), (2719, 721, 181), 2637, 0.009),
    ErpPoint(3, 50, 154.55, 0.36, (109.72, 41.94, 26.81, 4.71), (12214, 3248, 811), 2401, -0.035),
    ErpPoint(3, 75, 164.23, 0.49, (100.94, 37.82, 23.11, 4.30), (18193, 4840, 1211), 2401, -0.034),
    ErpPoint(3, 100, 190.56, 0.60, (92.57, 35.21, 21.11, 3.64), (24696, 6566, 1639), 2401, -0.081),
    ErpPoint(3, 150, 320.32, 0.76, (79.43, 31.02, 19.18, 3.17), (36054, 9513, 2371), 2401, -0.272),
    ErpPoint(3, 175, 473.23, 0.84, (74.90, 29.74, 18.34, 2.81), (42549, 11268, 2816), 2401, -0.315),
)

NGINX: Final = (
    # What is served, bytes of it, CPUs, requests a second measured, and how far the model is off.
    ("HTTPS, 1 KB", 1024, 2, 85_139, -0.055),
    ("HTTPS, 1 KB", 1024, 4, 178_395, -0.098),
    ("HTTPS, 1 KB", 1024, 8, 359_576, -0.105),
    ("HTTPS, 1 KB", 1024, 16, 690_329, -0.068),
    ("HTTPS, 1 KB", 1024, 32, 1_207_959, 0.065),
    ("HTTPS, 100 KB", 102_400, 4, 19_355, -0.002),
    ("HTTPS, 100 KB", 102_400, 16, 77_427, -0.002),
    ("HTTPS, 100 KB", 102_400, 32, 90_430, 0.08),
)
_ONE_CPU: Final = {1024: 40_207, 102_400: 4_830}
"""Requests a second with one CPU: the only figure of the test that the model is given."""
_NETWORK_BPS: Final = 80e9
"""Two network cards of 40 Gbit/s."""


def _at(time_ms: float) -> dict[str, Any]:
    return {"do": "compute", "to": "aws_instance.app", "time": f"{time_ms}ms"}


def erp_time_ms(point: ErpPoint) -> float:
    """Return the response time of a dialog step as the model sees it."""
    dialog, update, second, database = point.demand_ms
    rates = [n / point.lasted_s for n in point.done]
    # With ten users nothing queues, so what the CPU does not explain there is disk and network.
    calm = next(p for p in ERP if p.processes == point.processes and p.users == 10)
    waits = calm.measured_ms - calm.demand_ms[0] - calm.demand_ms[3]
    actions: dict[str, Any] = {
        "dialog": {
            "rate": str(rates[0]),
            "request": {
                "at": "aws_instance.app",
                "steps": [
                    _at(dialog),
                    _at(database),
                    {
                        "do": "call",
                        "to": "service.other",
                        "wait": milliseconds(waits / 1000),
                        "send": 1,
                        "receive": 1,
                    },
                ],
            },
        }
    }
    # The CPUs were busier than the three kinds of work explain; the rest is the system's own.
    explained = rates[0] * (dialog + database) + rates[1] * update + rates[2] * second
    rest = point.cpu * 2000 - explained
    others = [("update", rates[1], update), ("second", rates[2], second)]
    if rest > 0:
        others.append(("system", rest / 10, 10.0))
    for name, rate, time in others:
        steps = {"at": f"aws_instance.{name}", "steps": [_at(time)]}
        actions[name] = {"rate": str(rate), "request": steps}
    runtime = [
        {"target": f"aws_instance.{name}", "vcpus": cpus, "concurrency": places}
        for name, cpus, places in (
            ("app", 2, point.processes),
            ("update", 1, 4),
            ("second", 1, 1),
        )
    ]
    names = ("app", "update", "second", "system")
    model, _ = model_from(
        yaml.safe_dump(document(actions, runtime)),
        [r for name in names for r in machines_named(name, 1)],
    )
    found = steady_latency(model, [a.rate for a in model.actions], "average")
    return next(entry.mean_ms or 0.0 for entry in found if entry.action == "dialog")


def nginx_most(size: int, cpus: int) -> float:
    """Return the most requests a second with so many CPUs, given the figure for one."""
    rate = 1000.0
    steps = [{"do": "compute", "time": f"{1000 / _ONE_CPU[size]}ms"}]
    # The bytes on the wire: the file and the headers of a small answer.
    network = {"do": "compute", "to": "aws_instance.wire", "time": f"{8e3 * size / _NETWORK_BPS}ms"}
    model, _ = model_from(
        yaml.safe_dump(
            document(
                {
                    "get": {
                        "rate": str(rate),
                        "request": {"at": "aws_instance.web", "steps": [*steps, network]},
                    }
                },
                [
                    {"target": "aws_instance.web", "vcpus": cpus},
                    {"target": "aws_instance.wire", "vcpus": 1},
                ],
            )
        ),
        [*machines_named("web", 1), *machines_named("wire", 1)],
    )
    settled = steady_state(model, [a.rate for a in model.actions])
    return rate / max(settled.system.use)
