"""Azure's apps and functions, and the plan that carries them; serverless databases.

A web app has no size of its own: it runs on every instance of its App Service plan, and the plan
is what is paid for and what scales. A function app runs there too, except on the Consumption and
Flex Consumption plans, which run as many instances as the functions need, and on Elastic Premium
plans, which do the same with instances of the plan.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.parts import blocks
from stackweight.timeline.readers.units import Serverless

__all__ = [
    "PLANS",
    "Database",
    "automatic_web",
    "functions",
    "plan_of",
    "plan_size",
    "serverless_database",
]

PLANS: Final = ("azurerm_service_plan", "azurerm_app_service_plan")
_GIB: Final = 1024**3
_APPS: Final = re.compile(
    r"azurerm_((linux|windows)_(web|function)_app(_slot)?|app_service|function_app"
    r"|logic_app_standard)"
)
_FUNCTIONS: Final = re.compile(r"azurerm_((linux|windows)_function_app|function_app)")
_ELASTIC: Final[Mapping[str, tuple[float, float]]] = {
    "EP1": (1, 3.5), "EP2": (2, 7), "EP3": (4, 14), "WS1": (1, 3.5), "WS2": (2, 7), "WS3": (4, 14),
}  # fmt: skip
"""CPUs and GiB of memory of the sizes that are priced by both."""
_SQL_SERVERLESS: Final = re.compile(r"(?:GP|HS)_S_Gen5_(\d+)")
_FLEX: Final[Mapping[int, tuple[float, float]]] = {512: (0.25, 4), 2048: (1, 16), 4096: (2, 32)}
"""CPUs and HTTP requests at once of a Flex Consumption instance, by its memory in MB.

https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/azure-functions/functions-concurrency.md
"""


@dataclass(frozen=True, slots=True)
class Database:
    """A database whose CPUs follow its work.

    Attributes:
        low: Fewest vCores while it isn't paused.
        high: Most vCores.
        pauses_after: Seconds without work until it pauses, or None when it never does.
    """

    low: float
    high: float
    pauses_after: float | None


def plan_of(address: str, links: Links) -> str | None:
    """Return the plan that an app runs on, or None for anything else."""
    if not _APPS.fullmatch(links.graph.resources[address].type):
        return None
    return next(iter(links.used_by(address, *PLANS)), None)


def _sku(plan: Mapping[str, Any]) -> str:
    return text(plan.get("sku_name")) or text(at(plan, "sku", "size")) or ""


def plan_size(plan: str, links: Links) -> tuple[float, float] | None:
    """Return the CPUs and the bytes of memory of one instance of a plan, where they are known."""
    found = _ELASTIC.get(_sku(links.attrs(plan)))
    return (found[0], found[1] * _GIB) if found is not None else None


def automatic_web(address: str, links: Links) -> Serverless | None:
    """Return how App Service scales a web app by itself, on a plan that has this switched on."""
    kind = links.graph.resources[address].type
    if _FUNCTIONS.fullmatch(kind):
        return None
    plan = address if kind in PLANS else plan_of(address, links)
    own = links.attrs(plan) if plan is not None else {}
    most = number(own.get("maximum_elastic_worker_count"))
    if plan is None or own.get("premium_plan_auto_scale_enabled") is not True or most is None:
        return None
    size = plan_size(plan, links)
    return Serverless(
        min(max(number(own.get("worker_count")) or 1.0, 1.0), most),
        most,
        1000.0,
        share=0.0,  # it goes by how the instances fare, not by the number of requests
        cpu_share=value_of("appservice.cpu_target"),
        grow=value_of("appservice.instances_per_s"),
        vcpus=size[0] if size else None,
        memory=size[1] if size else None,
        spare=value_of("appservice.prewarmed"),
        keeps=value_of("appservice.keeps_s"),
        payer=plan,
        facts=(
            "appservice.cpu_target", "appservice.instances_per_s", "appservice.prewarmed",
            "appservice.keeps_s",
        ),
    )  # fmt: skip


def functions(address: str, links: Links) -> Serverless | None:
    """Return how a function app gets its instances; None when its plan has a fixed number."""
    kind, attrs = links.graph.resources[address].type, links.attrs(address)
    if kind == "azurerm_function_app_flex_consumption":
        return _flex(attrs)
    if not _FUNCTIONS.fullmatch(kind):
        return None
    plan = plan_of(address, links)
    sku = _sku(links.attrs(plan)) if plan is not None else text(attrs.get("plan_size")) or "Y1"
    config = at(attrs, "site_config")
    limit = number(at(config, "app_scale_limit")) or None
    linux = "linux" in kind or (text(at(attrs, "os_type")) or "").lower() == "linux"
    grow = value_of("functions.http_instances_per_s")
    if sku.startswith("EP") and plan is not None:
        return _premium(attrs, plan, links, limit, linux, grow)
    if sku not in ("Y1", "Dynamic", ""):
        return None
    most = "functions.linux_instances" if linux else "functions.windows_instances"
    return Serverless(
        0.0,
        limit or value_of(most),
        100.0,
        cpu_share=value_of("functions.cpu_target"),
        grow=grow,
        vcpus=1.0,
        memory=1.5 * _GIB,
        facts=("functions.http_instances_per_s", most, "functions.cpu_target"),
    )


def _premium(
    attrs: Mapping[str, Any], plan: str, links: Links, limit: float | None, linux: bool, grow: float
) -> Serverless:
    own, config = links.attrs(plan), at(attrs, "site_config")
    size = plan_size(plan, links)
    fact = "functions.premium_linux" if linux else "functions.premium_windows"
    most = number(own.get("maximum_elastic_worker_count")) or value_of(fact)
    high = min(limit, most) if limit is not None else most
    ready = number(at(config, "elastic_instance_minimum")) or 1.0
    low = min(max(ready, number(own.get("worker_count")) or 1.0, 1.0), high)
    warmed = number(at(config, "pre_warmed_instance_count"))
    return Serverless(
        low,
        high,
        100.0,
        cpu_share=value_of("functions.cpu_target"),
        grow=grow,
        vcpus=size[0] if size else None,
        memory=size[1] if size else None,
        spare=warmed if warmed is not None else value_of("functions.prewarmed"),
        payer=plan,
        facts=(
            "functions.http_instances_per_s", fact, "functions.cpu_target", "functions.prewarmed",
        ),
    )  # fmt: skip


def _flex(attrs: Mapping[str, Any]) -> Serverless:
    memory = int(number(attrs.get("instance_memory_in_mb")) or 2048)
    cpus, usual = _FLEX.get(memory, (memory / 2048, memory / 128))
    ready = [
        number(b.get("instance_count")) or 0.0
        for b in blocks(attrs, "always_ready")
        if (text(b.get("name")) or "http") == "http"
    ]
    most = number(attrs.get("maximum_instance_count")) or value_of("functions.flex_instances")
    return Serverless(
        sum(ready),
        most + sum(ready),  # the limit is for those started on demand
        number(attrs.get("http_concurrency")) or usual,
        cpu_share=value_of("functions.cpu_target"),
        vcpus=cpus,
        memory=memory * 1024**2,
        facts=("functions.flex_instances", "functions.cpu_target"),
    )


def serverless_database(address: str, links: Links) -> Database | None:
    """Return the bounds of a serverless Azure SQL database, or None when it is no such thing."""
    if links.graph.resources[address].type != "azurerm_mssql_database":
        return None
    attrs = links.attrs(address)
    found = _SQL_SERVERLESS.fullmatch(text(attrs.get("sku_name")) or "")
    if found is None:
        return None
    high = float(found[1])
    low = number(attrs.get("min_capacity")) or value_of("azuresql.min_vcores")
    minutes = number(attrs.get("auto_pause_delay_in_minutes"))
    pause = minutes * 60 if minutes is not None else value_of("azuresql.pause_s")
    return Database(min(low, high), high, pause if pause > 0 else None)
