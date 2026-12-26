"""Services of Azure and Google Cloud under a load that rises and falls, against hand calculations.

Each test plays three hours: an hour at a tenth of the load, an hour at all of it and an hour at a
tenth again. The number of units that the load needs follows from the target and what one unit does.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

import pytest
import yaml
from support.estimating import MemoryPrices, resource
from support.scenarios import make_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.graph.services import with_services
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadEngine
from stackweight.load.trace import TraceStore
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source
from stackweight.timeline.build import build_model
from stackweight.timeline.cost import Averages, averages_of
from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import Run, simulate

CATALOG = Catalog.load_builtin()
STEP = 60.0


@dataclass(slots=True)
class Played:
    """A run of a stack."""

    model: LoadModel
    run: Run
    averages: Averages

    def pool(self, address: str) -> int:
        return next(p for p, pool in enumerate(self.model.pools) if address in pool.members)

    def serving(self, address: str) -> list[float]:
        return self.run.series.ready[self.pool(address)]

    def ends(self, address: str) -> tuple[float, float, float]:
        """Return the units at the end of each hour."""
        found = self.serving(address)
        return found[58], found[118], found[178]


def play(
    items: Sequence[Resource],
    action: dict[str, Any],
    rate: float,
    *,
    uses: dict[str, tuple[str, str]] | None = None,
    shape: Sequence[float] = (0.1, 1.0, 0.1),
    repeats: bool = False,
    **more: Any,
) -> Played:
    """Play ``shape`` times ``rate`` requests a second, an hour each."""
    text = yaml.safe_dump(
        {"version": 1, "drivers": {"rate": {"kind": "count", "value": rate}},
         "actions": {"read": {"rate": "drivers.rate", **action}}, **more},
        sort_keys=False,
    )  # fmt: skip
    defs = compile_definitions(text)
    edges = [
        Edge(source=a, target=b, kind=EdgeKind.REFERENCE, attribute=name)
        for a, (b, name) in (uses or {}).items()
    ]
    stack = build_graph(make_stack(list(items), edges=edges), CATALOG)
    graph = with_services(stack, defs.doc.services, CATALOG)
    engine = LoadEngine(CATALOG, LibraryBenchmarks.load_builtin(), MemoryPrices())
    routed, _ = engine.route(graph, defs, LoadInputs(), frozenset(), TraceStore())
    rates = engine.action_rates(defs, LoadInputs())
    model = build_model(graph, defs, routed, rates, engine.benchmarks, MemoryPrices())
    curve = Curve(STEP, [s for s in shape for _ in range(60)], repeats=repeats)
    run = simulate(model, curve)
    return Played(model, run, averages_of(model, run, graph))


def calls(do: str, to: str, at: str = "aws_instance.app") -> dict[str, Any]:
    """Return a request that does one thing at a service."""
    return {"request": {"at": at, "steps": [{"do": do, "to": to, "wait": "2ms"}]}}


APP = resource("aws_instance.app", attrs={"instance_type": "x9.fictional"})


def limits(address: str, **given: float) -> dict[str, Any]:
    """Return what a service does at the size it has in the code, as the definition says it."""
    return {"services": {"it": {"resource": address, "limits": given}}}


def cores(address: str, vcpus: float, **more: Any) -> dict[str, Any]:
    return {"runtime": [{"target": address, "vcpus": vcpus, **more}]}


def work(at: str, ms: int = 10, **step: Any) -> dict[str, Any]:
    """Return a request that is CPU work and nothing else."""
    return {"request": {"at": at, "steps": [{"do": "compute", "time": f"{ms}ms", **step}]}}


def setting(target: str, metric: str, out: float, into: float, **action: Any) -> Resource:
    """Return an autoscale setting between 1 and 16 units, that adds and removes one."""

    def rule(limit: float, way: str) -> dict[str, Any]:
        trigger = {"metric_name": metric, "threshold": limit, "time_window": "PT5M",
                   "time_grain": "PT1M", "statistic": "Average", "time_aggregation": "Average",
                   "operator": "GreaterThan" if way == "Increase" else "LessThan"}  # fmt: skip
        change = {"direction": way, "type": "ChangeCount", "value": 1, "cooldown": "PT5M"}
        return {"metric_trigger": [trigger], "scale_action": [{**change, **action}]}

    profile = {
        "name": "usual",
        "capacity": [{"minimum": 1, "maximum": 16, "default": 1}],
        "rule": [rule(out, "Increase"), rule(into, "Decrease")],
    }
    return resource("azurerm_monitor_autoscale_setting.it", attrs={"profile": [profile]})


SETTING = "azurerm_monitor_autoscale_setting.it"


# Azure --------------------------------------------------------------------------------------------


@pytest.mark.follows("azurerm_eventhub_namespace: throughput units")
def test_auto_inflate_adds_throughput_units_and_keeps_them() -> None:
    address = "azurerm_eventhub_namespace.bus"
    attrs = {"sku": "Standard", "capacity": 1, "auto_inflate_enabled": True,
             "maximum_throughput_units": 10}  # fmt: skip
    found = play([APP, resource(address, attrs=attrs)], calls("queue_message", address), 5000)
    # 5000 events a second at 90% of 1000 each: 5.6, so six, and none is given back.
    assert found.ends(address) == (1, 6, 6)
    assert found.averages.counts[address] == pytest.approx((1 + 6 + 6) / 3, rel=0.02)
    fixed = play(
        [APP, resource(address, attrs={**attrs, "auto_inflate_enabled": False})],
        calls("queue_message", address), 5000,
    )  # fmt: skip
    assert fixed.ends(address) == (1, 1, 1)


def test_large_events_need_throughput_units_for_their_bytes() -> None:
    """A unit takes 1,000 events a second or 1 MB: 1,500 of 4 KB need 6 MB, 6.7 units at 90%."""
    address = "azurerm_eventhub_namespace.bus"
    attrs = {"sku": "Standard", "capacity": 1, "auto_inflate_enabled": True,
             "maximum_throughput_units": 10}  # fmt: skip
    action = calls("queue_message", address)
    action["request"]["steps"][0]["send"] = "4KB"
    found = play([APP, resource(address, attrs=attrs)], action, 1500)
    assert found.ends(address) == (1, 7, 7)


@pytest.mark.parametrize(("size", "refused"), [("500B", 0.0), ("4KB", 0.5)])
def test_large_records_fill_a_shard_by_their_bytes(size: str, refused: float) -> None:
    address = "aws_kinesis_stream.events"
    action = calls("queue_message", address)
    action["request"]["steps"][0]["send"] = size
    found = play([APP, resource(address, attrs={"shard_count": 2})], action, 1000, shape=(1.0,))
    lost = max(max(column) for column in found.run.series.lost)
    assert lost == pytest.approx(refused, abs=0.01)


@pytest.mark.follows("azurerm_servicebus_namespace: messaging units")
def test_messaging_units_double_and_halve() -> None:
    address = "azurerm_servicebus_namespace.bus"
    items = [
        APP,
        resource(address, attrs={"sku": "Premium", "capacity": 1}),
        setting(
            address, "NamespaceCpuUsage", 75, 25, type="ServiceAllowedNextValue", cooldown="PT10M"
        ),
    ]
    found = play(
        items, calls("queue_message", address), 2900,
        uses={SETTING: (address, "target_resource_id")},
        **limits(address, queue_message_per_s=1000),
    )  # fmt: skip
    assert found.ends(address) == (1, 4, 1)
    assert set(found.serving(address)) == {1, 2, 4}


@pytest.mark.follows("azurerm_api_management: units")
def test_units_of_api_management_follow_its_capacity() -> None:
    address = "azurerm_api_management.api"
    items = [
        resource(address, attrs={"sku_name": "Standard_1"}),
        setting(address, "Capacity", 70, 30, cooldown="PT30M"),
    ]
    found = play(
        [APP, *items], calls("call", address), 2000,
        uses={SETTING: (address, "target_resource_id")},
        **limits(address, api_request_per_s=1000, service_call_per_s=1000),
    )  # fmt: skip
    # Three units run at 67%, two at 100%.
    assert found.ends(address)[:2] == (1, 3)


def test_api_management_adds_no_unit_while_one_is_coming() -> None:
    """A unit takes 15 minutes, in which the service is locked, however short the cooldown is."""
    address = "azurerm_api_management.api"
    items = [
        resource(address, attrs={"sku_name": "Standard_1"}),
        setting(address, "Capacity", 70, 30, cooldown="PT5M"),
    ]
    found = play(
        [APP, *items], calls("call", address), 1200,
        uses={SETTING: (address, "target_resource_id")},
        **limits(address, api_request_per_s=1000, service_call_per_s=1000),
    )  # fmt: skip
    changes = [c.at for c in found.run.changes[found.pool(address)] if c.after > c.before]
    assert len(changes) > 1
    assert min(b - a for a, b in pairwise(changes)) >= 900


@pytest.mark.follows("azurerm_application_gateway: instances and capacity units")
def test_a_gateway_grows_with_its_traffic_and_is_paid_by_the_traffic() -> None:
    address = "azurerm_application_gateway.edge"
    attrs = {"sku": [{"name": "Standard_v2", "tier": "Standard_v2"}],
             "autoscale_configuration": [{"min_capacity": 1, "max_capacity": 20}]}  # fmt: skip
    app = "azurerm_linux_virtual_machine.app"
    action = {"path": [address], "at": app, "reply": "1MB",
              "steps": [{"do": "compute", "time": "1ms"}]}  # fmt: skip
    items = [resource(address, attrs=attrs), resource(app, attrs={"size": "Standard_X1"})]
    found = play(items, {"request": action}, 200)
    # 200 MB a second at 80% of 62.5 MB each.
    assert found.ends(address) == (1, 4, 1)
    billed = found.averages.usage[address]["capacity_units"]
    assert 10 < billed < 720, "it can't carry all of it until the new instances are there"
    steady = play(items, {"request": action}, 200, shape=(1.0, 1.0))
    # Settled from the start: 200 MB a second of 2.22 megabits each.
    assert steady.averages.usage[address]["capacity_units"] == pytest.approx(200e6 / 277_500)
    quiet = play(items, {"request": action}, 1)
    assert quiet.averages.usage[address]["capacity_units"] == 10, "what the least instance reserves"


COSMOS = ("sql_container", "mongo_collection", "cassandra_table", "gremlin_graph", "table")


@pytest.mark.follows("azurerm_cosmosdb_sql_container: request units")
@pytest.mark.follows("azurerm_cosmosdb_mongo_collection: request units")
@pytest.mark.follows("azurerm_cosmosdb_cassandra_table: request units")
@pytest.mark.follows("azurerm_cosmosdb_gremlin_graph: request units")
@pytest.mark.follows("azurerm_cosmosdb_table: request units")
@pytest.mark.parametrize("kind", COSMOS)
def test_autoscale_throughput_costs_the_most_of_each_hour(kind: str) -> None:
    address = f"azurerm_cosmosdb_{kind}.orders"
    attrs = {"autoscale_settings": [{"max_throughput": 10_000}]}
    action = calls("db_read", address)
    action["request"]["steps"][0] |= {"send": 0, "receive": 1000}
    found = play([APP, resource(address, attrs=attrs)], action, 5000)
    # A read of 1 KB is one request unit: 500 a second cost the least there is, a tenth.
    hours = found.averages.usage[address]["provisioned_ru_per_s"]
    assert hours == pytest.approx((1000 + 5000 + 1000) / 3, rel=0.02)
    assert found.averages.paid[address][1] == pytest.approx(5000 / hours, rel=0.02)


@pytest.mark.follows("azurerm_mssql_database: vCores")
def test_a_serverless_database_costs_the_cores_it_uses() -> None:
    address = "azurerm_mssql_database.shop"
    attrs = {"sku_name": "GP_S_Gen5_8", "min_capacity": 1, "auto_pause_delay_in_minutes": 30}
    items = [APP, resource(address, attrs=attrs)]
    action = work("aws_instance.app", to=address)
    found = play(items, action, 400)
    # 400 times 10 ms are four cores.
    first, middle, last = found.ends(address)
    assert (first, last) == (1, 1)
    assert middle == pytest.approx(4, rel=0.03)
    paid = found.averages.usage[address]["vcore_hours_per_month"]
    assert paid == pytest.approx(730 * (1 + 4 + 1) / 3, rel=0.03)
    idle = play(items, action, 400, shape=(1.0, 0.0, 0.0))
    series = idle.run.series.paid[idle.pool(address)]
    assert series[85] == 1, "it waits for half an hour before it pauses"
    assert series[95] == 0


PLAN = "azurerm_service_plan.plan"


@pytest.mark.follows("azurerm_service_plan: instances by an autoscale setting")
@pytest.mark.follows("azurerm_app_service_plan: instances by an autoscale setting")
@pytest.mark.parametrize(
    ("plan", "app", "size"),
    [
        ("azurerm_service_plan.plan", "azurerm_linux_web_app.web",
         {"sku_name": "P1v3", "worker_count": 1, "os_type": "Linux"}),
        ("azurerm_app_service_plan.plan", "azurerm_app_service.web",
         {"sku": [{"size": "S1", "tier": "Standard", "capacity": 1}]}),
    ],
)  # fmt: skip
def test_a_web_app_runs_on_the_instances_of_its_plan(plan: str, app: str, size: dict) -> None:
    items = [resource(plan, attrs=size), resource(app), setting(plan, "CpuPercentage", 70, 25)]
    found = play(
        items, work(app), 300,
        uses={SETTING: (plan, "target_resource_id"), app: (plan, "service_plan_id")},
        **cores(app, 1),
    )  # fmt: skip
    # 300 times 10 ms are three CPUs: four instances are 75% busy, five 60%. When the fifth has
    # come, the last five minutes still hold some at 75%, so their average is over 70% once more.
    assert found.ends(app)[:2] == (1, 6)
    average = sum(found.serving(app)) / 180
    assert found.averages.counts[plan] == pytest.approx(average, rel=0.05)


def test_apps_that_share_a_plan_are_named() -> None:
    apps = ["azurerm_linux_web_app.one", "azurerm_linux_web_app.two"]
    action = work(apps[0])
    action["request"]["steps"].append({"do": "compute", "time": "1ms", "to": apps[1]})
    found = play(
        [resource(PLAN, attrs={"sku_name": "P1v3", "worker_count": 2}), *map(resource, apps)],
        action, 10, uses={a: (PLAN, "service_plan_id") for a in apps},
    )  # fmt: skip
    said = {label for label, _, why in found.model.gaps if "shares the instances" in why}
    assert said == set(apps)


@pytest.mark.follows("azurerm_linux_function_app: instances")
@pytest.mark.follows("azurerm_windows_function_app: instances")
@pytest.mark.follows("azurerm_function_app: instances")
@pytest.mark.follows("azurerm_function_app_flex_consumption: instances")
@pytest.mark.parametrize(
    "kind", ["linux_function_app", "windows_function_app", "function_app",
             "function_app_flex_consumption"],
)  # fmt: skip
def test_functions_run_as_many_instances_as_the_requests_need(kind: str) -> None:
    address = f"azurerm_{kind}.api"
    found = play([resource(address)], work(address), 340)
    # 3.4 CPUs of work at 70% of one CPU each: 4.9.
    assert max(found.serving(address)) == 5
    assert found.run.series.paid[found.pool(address)][170] == 1


def test_the_limits_of_each_functions_plan() -> None:
    def most(kind: str, **attrs: Any) -> float:
        elastic = play([resource(f"azurerm_{kind}.api", attrs=attrs)],
                       work(f"azurerm_{kind}.api"), 1).model.pools[0].group.elastic  # fmt: skip
        assert elastic is not None
        return elastic.high

    assert most("linux_function_app") == 100
    assert most("windows_function_app") == 200
    assert most("windows_function_app", site_config=[{"app_scale_limit": 7}]) == 7
    assert most("function_app_flex_consumption") == 100
    ready = [
        {"name": "http", "instance_count": 3},
        {"name": "function:nightly", "instance_count": 1},
    ]
    assert (
        most("function_app_flex_consumption", maximum_instance_count=40, always_ready=ready) == 43
    )


@pytest.mark.follows("azurerm_service_plan: instances of an Elastic Premium plan")
def test_an_elastic_premium_plan_pays_for_its_instances_and_a_warm_one() -> None:
    app = "azurerm_linux_function_app.api"
    plan = resource(PLAN, attrs={"sku_name": "EP1", "worker_count": 1, "os_type": "Linux",
                                 "maximum_elastic_worker_count": 10})  # fmt: skip
    found = play([plan, resource(app)], work(app), 340, uses={app: (PLAN, "service_plan_id")})
    paid = found.run.series.paid[found.pool(app)]
    assert (paid[58], paid[118]) == (2, 6), "one or five at work and one kept warm"
    assert found.averages.counts[PLAN] == pytest.approx(sum(paid) / len(paid))
    fixed = play(
        [resource(PLAN, attrs={"sku_name": "S1", "worker_count": 3}), resource(app)],
        work(app), 340, uses={app: (PLAN, "service_plan_id")}, **cores(app, 1),
    )  # fmt: skip
    assert fixed.ends(app) == (3, 3, 3), "a dedicated plan doesn't scale its functions"


@pytest.mark.follows("azurerm_service_plan: automatic scaling")
def test_automatic_scaling_of_app_service() -> None:
    app = "azurerm_linux_web_app.web"
    attrs = {"sku_name": "P1v3", "worker_count": 1, "premium_plan_auto_scale_enabled": True,
             "maximum_elastic_worker_count": 10}  # fmt: skip
    found = play([resource(PLAN, attrs=attrs), resource(app)], work(app), 340,
                 uses={app: (PLAN, "service_plan_id")}, **cores(app, 1))  # fmt: skip
    paid = found.run.series.paid[found.pool(app)]
    # 3.4 CPUs at 70%: five, and one more that waits. The first comes after a minute.
    assert (paid[58], paid[118], paid[178]) == (2, 6, 2)
    assert [round(n) for n in found.serving(app)[60:65]] == [2, 3, 4, 5, 5]
    assert found.averages.counts[PLAN] == pytest.approx(sum(paid) / len(paid))


SETS = ("linux", "windows", "orchestrated")


@pytest.mark.follows("azurerm_linux_virtual_machine_scale_set: instances")
@pytest.mark.follows("azurerm_windows_virtual_machine_scale_set: instances")
@pytest.mark.follows("azurerm_orchestrated_virtual_machine_scale_set: instances")
@pytest.mark.follows("azurerm_virtual_machine_scale_set: instances")
@pytest.mark.parametrize("kind", [*(f"{k}_virtual_machine_scale_set" for k in SETS),
                                  "virtual_machine_scale_set"])  # fmt: skip
def test_every_kind_of_scale_set_scales(kind: str) -> None:
    address = f"azurerm_{kind}.web"
    old = kind == "virtual_machine_scale_set"
    attrs = {"sku": [{"name": "Standard_X1", "capacity": 1}]} if old else {"instances": 1}
    found = play(
        [resource(address, attrs=attrs), setting(address, "Percentage CPU", 70, 25)],
        work(address), 300, uses={SETTING: (address, "target_resource_id")}, **cores(address, 1),
    )  # fmt: skip
    # Five would do. The average of five minutes that adds the sixth began before the fifth came.
    assert found.ends(address)[:2] == (1, 6)
    assert found.averages.counts[address] > 1


def test_predictive_autoscale_has_the_instances_there_before_the_load() -> None:
    address = "azurerm_linux_virtual_machine_scale_set.web"
    plain = setting(address, "Percentage CPU", 70, 25)
    predictive = AttrValue(
        value=[{"scale_mode": "Enabled", "look_ahead_time": "PT10M"}], source=Source.CODE
    )
    ahead = plain.model_copy(update={"attributes": {**plain.attributes, "predictive": predictive}})
    serving = []
    for rule in (plain, ahead):
        found = play(
            [resource(address), rule], work(address), 300, repeats=True,
            uses={SETTING: (address, "target_resource_id")}, **cores(address, 1),
        )  # fmt: skip
        serving.append(found.serving(address)[60])
    assert serving == [1, 5]


@pytest.mark.follows("azurerm_container_app: replicas")
def test_a_container_app_follows_its_requests() -> None:
    address = "azurerm_container_app.api"
    template = {"min_replicas": 1, "max_replicas": 20,
                "container": [{"cpu": 1, "memory": "2Gi"}],
                "http_scale_rule": [{"concurrent_requests": "50"}]}  # fmt: skip
    found = play([resource(address, attrs={"template": [template]})], work(address, 1), 240)
    assert found.ends(address) == (1, 5, 1)


# Google Cloud -------------------------------------------------------------------------------------


def spanner(**bounds: int) -> Resource:
    config = {"autoscaling_limits": [bounds],
              "autoscaling_targets": [{"high_priority_cpu_utilization_percent": 50,
                                       "storage_utilization_percent": 90}]}  # fmt: skip
    return resource("google_spanner_instance.main", attrs={"autoscaling_config": [config]})


@pytest.mark.follows("google_spanner_instance: nodes")
@pytest.mark.parametrize(
    "bounds",
    [{"min_nodes": 2, "max_nodes": 20},
     {"min_processing_units": 2000, "max_processing_units": 20000}],
)  # fmt: skip
def test_spanner_follows_its_cpu(bounds: dict[str, int]) -> None:
    address = "google_spanner_instance.main"
    found = play([APP, spanner(**bounds)], calls("db_read", address), 20_000,
                 **limits(address, db_read_per_s=10_000))  # fmt: skip
    # Two nodes read 10000 rows a second, so one at 50% reads 2500.
    assert found.ends(address) == (2, 8, 2)


def test_spanner_without_a_known_capacity_says_what_is_missing() -> None:
    address = "google_spanner_instance.main"
    found = play([APP, spanner(min_nodes=2, max_nodes=20)], calls("db_read", address), 20_000)
    assert found.ends(address) == (2, 2, 2)
    assert any(g[0] == address and g[1] == "db_read_per_s" for g in found.model.gaps)


@pytest.mark.follows("google_bigtable_instance: nodes")
def test_bigtable_follows_its_cpu() -> None:
    address = "google_bigtable_instance.events"
    config = {"min_nodes": 1, "max_nodes": 10, "cpu_target": 60}
    item = resource(address, attrs={"cluster": [{"autoscaling_config": [config]}]})
    found = play([APP, item], calls("db_read", address), 29_000,
                 **limits(address, db_read_per_s=10_000))  # fmt: skip
    # 29000 rows at 60% of 10000 each: 4.8.
    assert found.ends(address) == (1, 5, 1)


@pytest.mark.follows("google_sql_database_instance: nodes of a read pool")
def test_a_read_pool_of_cloud_sql_follows_its_cpu() -> None:
    address = "google_sql_database_instance.readers"
    config = {"enabled": True, "min_node_count": 2, "max_node_count": 20,
              "scale_in_cooldown_seconds": 300, "scale_out_cooldown_seconds": 300,
              "target_metrics": [{"metric": "AVERAGE_CPU_UTILIZATION",
                                  "target_value": 0.5}]}  # fmt: skip
    settings = {"tier": "db-custom-4-15360", "read_pool_auto_scale_config": [config]}
    attrs = {"instance_type": "READ_POOL_INSTANCE", "settings": [settings]}
    found = play([APP, resource(address, attrs=attrs)], work("aws_instance.app", to=address), 1500,
                 **cores(address, 4))  # fmt: skip
    # 15 CPUs of work at half of four each: 7.5.
    assert found.ends(address) == (2, 8, 2)
    assert found.averages.ratios[address] == pytest.approx(4 / 2, rel=0.1)


@pytest.mark.follows("google_alloydb_instance: nodes of a read pool")
def test_a_read_pool_of_alloydb_scales_as_an_instance_group() -> None:
    address = "google_alloydb_instance.readers"
    policy = {"enabled": True, "max_node_count": 20, "cool_down_period_sec": 60,
              "cpu_utilization": [{"utilization_target": 0.5}]}  # fmt: skip
    night = {"name": "day", "cron_expression": "0 8 * * *", "duration_sec": 3600,
             "min_node_count": 4}  # fmt: skip
    pool = {"node_count": 2, "auto_scaling_config": [{"policy": [policy], "schedules": [night]}]}
    attrs = {"instance_type": "READ_POOL", "machine_config": [{"cpu_count": 4}],
             "read_pool_config": [pool]}  # fmt: skip
    found = play([APP, resource(address, attrs=attrs)], work("aws_instance.app", to=address), 1500)
    assert found.ends(address) == (2, 8, 2)
    rule = found.model.pools[found.pool(address)].group.scaling
    assert rule is not None
    assert (rule.plans[0].cron, rule.plans[0].min, rule.warm_up) == ("0 8 * * *", 4, 60)


RUN_V2 = {"template": [{"containers": [{"resources": [{"limits": {"cpu": "1"}}]}]}]}
RUN_V1 = {"template": [{"spec": [{"containers": [{"resources": [{"limits": {"cpu": "1"}}]}]}]}]}


@pytest.mark.follows("google_cloud_run_v2_service: instances")
@pytest.mark.follows("google_cloud_run_service: instances")
@pytest.mark.follows("google_cloudfunctions2_function: instances")
@pytest.mark.follows("google_cloudfunctions_function: instances")
@pytest.mark.parametrize(
    ("address", "attrs", "most"),
    [
        # 2.9 CPUs of work at 60% of one each: 4.8.
        ("google_cloud_run_v2_service.api", RUN_V2, 5),
        ("google_cloud_run_service.api", RUN_V1, 5),
        ("google_cloudfunctions2_function.api",
         {"service_config": [{"available_cpu": "1", "available_memory": "512Mi",
                              "max_instance_request_concurrency": 80}]}, 5),
        # One request at a time: 2.9 at once.
        ("google_cloudfunctions_function.api", {"available_memory_mb": 2048}, 3),
    ],
)  # fmt: skip
def test_instances_of_cloud_run_and_functions(address: str, attrs: dict, most: float) -> None:
    found = play([resource(address, attrs=attrs)], work(address), 290)
    assert found.run.series.paid[found.pool(address)][118] == most
    assert found.run.series.paid[found.pool(address)][170] == 1


def test_cloud_run_is_paid_for_while_it_has_requests() -> None:
    """One instance with requests of 10 ms: each is paid for as 100 ms, and what overlaps once."""
    address = "google_cloud_run_v2_service.api"
    found = play([resource(address, attrs=RUN_V2)], work(address), 10).averages.usage[address]
    share = found["instance_seconds_per_month"] / (730 * 3600)
    # An hour at ten a second between two at one.
    assert share == pytest.approx(((1 - math.exp(-1)) + 2 * (1 - math.exp(-0.1))) / 3, rel=0.05)
    assert found["idle_instance_seconds_per_month"] == 0
    kept = {"template": [{**RUN_V2["template"][0], "scaling": [{"min_instance_count": 1}]}]}
    found = play([resource(address, attrs=kept)], work(address), 10).averages.usage[address]
    assert found["idle_instance_seconds_per_month"] / (730 * 3600) == pytest.approx(1 - share)
    always = {"template": [{"containers": [{"resources": [{"cpu_idle": False}]}]}]}
    found = play([resource(address, attrs=always)], work(address), 10).averages.usage[address]
    assert found["instance_seconds_per_month"] == pytest.approx(730 * 3600)


def test_the_settings_of_cloud_run_count() -> None:
    def elastic(address: str, **attrs: Any) -> Any:
        return play([resource(address, attrs=attrs)], work(address), 1).model.pools[0].group

    v2 = "google_cloud_run_v2_service.api"
    limits_ = [{"resources": [{"limits": {"cpu": "0.5"}}]}]
    small = elastic(v2, template=[{"containers": limits_}])
    assert small.concurrency == 1, "under one CPU it takes one request at a time"
    own = [{"min_instance_count": 1, "max_instance_count": 9, "cpu_utilization": 0.75,
            "concurrency_utilization": 0.0}]  # fmt: skip
    group = elastic(v2, scaling=[{"min_instance_count": 3, "max_instance_count": 5}],
                    template=[{"scaling": own}])  # fmt: skip
    found = group.elastic
    assert (found.low, found.high, found.cpu_share, found.share) == (3, 5, 0.75, 0)
    fixed = elastic(v2, scaling=[{"scaling_mode": "MANUAL", "manual_instance_count": 4}])
    assert (fixed.elastic.low, fixed.elastic.high) == (4, 4)
    notes = {"autoscaling.knative.dev/minScale": "2", "autoscaling.knative.dev/maxScale": "6"}
    v1 = elastic("google_cloud_run_service.api", template=[{"metadata": [{"annotations": notes}]}])
    assert (v1.elastic.low, v1.elastic.high) == (2, 6)


@pytest.mark.follows("google_cloud_run_v2_worker_pool: instances")
def test_a_worker_pool_follows_its_cpu_when_it_may() -> None:
    address = "google_cloud_run_v2_worker_pool.jobs"
    own = {"scaling_mode": "AUTOMATIC", "min_instance_count": 1, "max_instance_count": 20}
    found = play([resource(address, attrs={"scaling": [own]})], work(address), 290)
    assert found.run.series.paid[found.pool(address)][118] == 5
    fixed = play([resource(address, attrs={"scaling": [{"manual_instance_count": 3}]})],
                 work(address), 290)  # fmt: skip
    assert set(fixed.run.series.paid[0]) == {3}


@pytest.mark.follows("google_app_engine_standard_app_version: instances")
@pytest.mark.follows("google_app_engine_flexible_app_version: instances")
def test_app_engine() -> None:
    standard = "google_app_engine_standard_app_version.web"
    own = {"target_cpu_utilization": 0.5, "target_throughput_utilization": 0.5, "max_instances": 30}
    attrs = {"automatic_scaling": [{"max_concurrent_requests": 4,
                                    "standard_scheduler_settings": [own]}]}  # fmt: skip
    wait = [{"do": "compute", "time": "1ms"}, {"do": "call", "to": "service.other", "wait": "99ms"}]
    action = {"request": {"at": standard, "steps": wait}}
    found = play([resource(standard, attrs=attrs)], action, 100,
                 services={"other": {"kind": "api"}}, **cores(standard, 1))  # fmt: skip
    # Ten requests at once, two to an instance.
    assert found.run.series.paid[found.pool(standard)][118] == 5
    flexible = "google_app_engine_flexible_app_version.web"
    policy = {"cpu_utilization": [{"target_utilization": 0.6}], "min_total_instances": 1}
    attrs = {"automatic_scaling": [policy], "resources": [{"cpu": 1}]}
    assert play([resource(flexible, attrs=attrs)], work(flexible), 290).ends(flexible) == (1, 5, 1)


@pytest.mark.follows("google_compute_instance_group_manager: instances")
@pytest.mark.follows("google_compute_region_instance_group_manager: instances")
@pytest.mark.parametrize("kind", ["instance_group_manager", "region_instance_group_manager"])
def test_instance_groups_scale(kind: str) -> None:
    address, scaler = f"google_compute_{kind}.web", "google_compute_autoscaler.web"
    policy = {"min_replicas": 1, "max_replicas": 20, "cpu_utilization": [{"target": 0.6}]}
    found = play(
        [resource(address, attrs={"target_size": 1}),
         resource(scaler, attrs={"autoscaling_policy": [policy]})],
        work(address), 290, uses={scaler: (address, "target")}, **cores(address, 1),
    )  # fmt: skip
    assert found.ends(address) == (1, 5, 1)


# Services that share, and those for clients that stay ---------------------------------------------

SHARED = {
    "sql": ("sql_container", "sql_database", "database_name"),
    "mongo": ("mongo_collection", "mongo_database", "database_name"),
    "cassandra": ("cassandra_table", "cassandra_keyspace", "cassandra_keyspace_id"),
    "gremlin": ("gremlin_graph", "gremlin_database", "database_name"),
}


@pytest.mark.follows("azurerm_cosmosdb_sql_database: request units shared by its containers")
@pytest.mark.follows("azurerm_cosmosdb_mongo_database: request units shared by its containers")
@pytest.mark.follows("azurerm_cosmosdb_cassandra_keyspace: request units shared by its containers")
@pytest.mark.follows("azurerm_cosmosdb_gremlin_database: request units shared by its containers")
@pytest.mark.parametrize("api", SHARED)
def test_containers_share_the_request_units_of_their_database(api: str) -> None:
    container, parent, name = SHARED[api]
    database = f"azurerm_cosmosdb_{parent}.shop"
    one, two, own = (f"azurerm_cosmosdb_{container}.{n}" for n in ("one", "two", "own"))
    units = {"autoscale_settings": [{"max_throughput": 10_000}]}
    items = [APP, resource(database, attrs=units), resource(one), resource(two),
             resource(own, attrs={"throughput": 9000})]  # fmt: skip
    steps = [{"do": "db_read", "to": to, "wait": "2ms", "send": 0, "receive": 1000}
             for to in (one, two, own)]  # fmt: skip
    found = play(items, {"request": {"at": "aws_instance.app", "steps": steps}}, 4000,
                 uses={a: (database, name) for a in (one, two, own)})  # fmt: skip
    # Each request reads 1 KB twice from the database, 8000 units a second at the most, and 800
    # in the quiet hours, which cost the least there is: a tenth of the maximum.
    paid = found.averages.usage[database]["provisioned_ru_per_s"]
    assert paid == pytest.approx((1000 + 8000 + 1000) / 3, rel=0.02)
    assert one not in found.averages.usage
    pool = found.model.pools[found.pool(one)]
    assert (pool.label, set(pool.members)) == (database, {one, two})
    # The one with units of its own is a limit of its own, and nothing is missing.
    limits_ = [s.capacity for s in found.model.stations if s.dimension == "request_units_per_s"]
    assert sorted(limits_) == [9000, 10_000]
    assert found.pool(own) != found.pool(one)
    assert not [g for g in found.model.gaps if "cosmosdb" in g[0]]


@pytest.mark.follows("azurerm_signalr_service: units")
@pytest.mark.follows("azurerm_web_pubsub: units")
@pytest.mark.parametrize("kind", ["signalr_service", "web_pubsub"])
def test_units_for_clients_that_stay_connected(kind: str) -> None:
    address = f"azurerm_{kind}.live"
    attrs = {"sku": [{"name": "Premium_P1", "capacity": 1}]}
    if kind == "web_pubsub":
        attrs = {"sku": "Premium_P1", "capacity": 1}
    rule = setting(address, "ConnectionQuotaUtilization", 70, 20, type="ServiceAllowedNextValue",
                   cooldown="PT5M")  # fmt: skip
    # Each client stays for ten minutes: 8.5 a second are 5100 at once.
    action = {"ops": {"db_connection": 1}, "latency_ms": "10m"}
    found = play([APP, resource(address, attrs=attrs), rule], action, 8.5,
                 uses={SETTING: (address, "target_resource_id")},
                 relations=[{"op": "db_connection", "to": address}])  # fmt: skip
    # Eight units are 64% full, seven 73%. A unit takes four minutes, so the average of five minutes
    # that adds the ninth still has four of seven units in it.
    assert found.ends(address)[1] == 9
    assert found.averages.counts[address] == pytest.approx(sum(found.serving(address)) / 180, 0.05)
    assert any("above 10 units" in why for label, _, why in found.model.gaps if label == address)


@pytest.mark.follows("google_vertex_ai_index_endpoint_deployed_index: replicas")
def test_a_deployed_index_follows_its_cpu() -> None:
    address = "google_vertex_ai_index_endpoint_deployed_index.search"
    own = {"min_replica_count": 2, "max_replica_count": 9,
           "machine_spec": [{"machine_type": "e2-standard-16"}]}  # fmt: skip
    found = play([APP, resource(address, attrs={"dedicated_resources": [own]})],
                 work("aws_instance.app", to=address), 5500, **cores(address, 16))  # fmt: skip
    # 55 CPUs of work at 60% of 16 each: 5.7.
    assert found.ends(address) == (2, 6, 2)
    assert found.averages.ratios[address] == pytest.approx(10 / 3 / 2, rel=0.1)
