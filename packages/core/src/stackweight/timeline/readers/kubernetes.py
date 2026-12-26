"""How a Kubernetes workload scales: its HorizontalPodAutoscaler, or KEDA in front of one.

Every metric is a rule of its own and the largest wish counts, as in the controller. KEDA adds
the way to zero pods and back, and pods by the clock. Two autoscalers for one workload stop each
other: the controller then changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any, Final, Literal

from stackweight.kubernetes.metrics import follows
from stackweight.kubernetes.pods import mapping, mappings
from stackweight.kubernetes.scalers import EVERY_CONTAINER
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.knative import knative_scaling
from stackweight.timeline.readers.parts import joined
from stackweight.timeline.scaling import Idle, Jobs, Limit, Plan, Scaling, Select, Unread
from stackweight.timeline.schema import ScalingMetric

__all__ = ["autoscaled", "hpa_defaults", "resized"]

_SELECT: Final[Mapping[str, Select]] = {"Max": "most", "Min": "least", "Disabled": "off"}
_KEDA: Final = ("kubernetes_scaled_object", "kubernetes_http_scaled_object")
_FIRST: Final = ("cpu", "requests", "memory")
"""The order in which rules are listed; the others follow in the order of the code."""


def hpa_defaults(low: float, high: float) -> Scaling:
    """Return a HorizontalPodAutoscaler with the documented default behaviour."""
    return Scaling(
        name="HorizontalPodAutoscaler",
        min=low,
        max=high,
        target=80.0,
        period=value_of("hpa.period_s"),
        delay=value_of("hpa.metric_delay_s"),
        tolerance=value_of("hpa.tolerance"),
        window_in=value_of("hpa.scale_down_window_s"),
        burst_out=(value_of("hpa.scale_up_pods"), value_of("hpa.scale_up_percent") / 100),
        settles=value_of("hpa.metric_window_s"),
        facts=(
            "hpa.period_s",
            "hpa.tolerance",
            "hpa.scale_down_window_s",
            "hpa.scale_up_pods",
            "hpa.scale_up_percent",
            "hpa.metric_delay_s",
            "hpa.pod_metric_delay_s",
            "hpa.metric_window_s",
        ),
    )


def _limits(side: object) -> tuple[Limit, ...]:
    found: list[Limit] = []
    for policy in mappings(at(side, "policies")):
        value, every = number(policy.get("value")), number(policy.get("every"))
        if value is None or not every:
            continue
        if policy.get("type") == "Percent":
            found.append(Limit(every, share=value / 100))
        else:
            found.append(Limit(every, count=value))
    return tuple(found)


def _behaves(rule: Scaling, given: object) -> Scaling:
    """Put what the code's ``behavior`` sets in place of the defaults."""
    up, down = at(given, "up"), at(given, "down")
    if up is not None:
        policies = _limits(up)
        select = _SELECT.get(str(at(up, "select")), "most")
        if not policies and select != "most":  # the default policies, chosen between otherwise
            seconds = value_of("hpa.period_s")
            policies = (
                Limit(seconds, count=value_of("hpa.scale_up_pods")),
                Limit(seconds, share=value_of("hpa.scale_up_percent") / 100),
            )
        if policies:
            rule = replace(rule, burst_out=None, out_limits=policies, out_select=select)
        tolerance = number(at(up, "tolerance"))
        rule = replace(
            rule,
            window_out=number(at(up, "window")) or 0.0,
            tolerance_in=rule.tolerance,
            tolerance=tolerance if tolerance is not None else rule.tolerance,
        )
    if down is not None:
        window, tolerance = number(at(down, "window")), number(at(down, "tolerance"))
        rule = replace(
            rule,
            in_limits=_limits(down),
            in_select=_SELECT.get(str(at(down, "select")), "most"),
            window_in=window if window is not None else rule.window_in,
            tolerance_in=tolerance if tolerance is not None else rule.tolerance_in,
        )
    return rule


def _by_the_clock(attrs: Mapping[str, Any], source: str | None) -> Iterator[Plan | Unread]:
    """Yield the hours for which a cron trigger keeps a number of pods."""
    for metric in mappings(attrs.get("scaling_metrics")):
        if metric.get("kind") != "cron":
            continue
        start, end = text(metric.get("start")), text(metric.get("end"))
        pods = number(metric.get("value"))
        if start is None or end is None or pods is None:
            yield Unread("a cron trigger", "its hours or its number of pods are not known", source)
            continue
        most = number(attrs.get("max_replicas"))
        yield Plan(
            cron=start,
            until=end,
            timezone=text(metric.get("timezone")) or "UTC",
            min=min(pods, most) if most is not None else pods,
            source=source,
            label="cron trigger",
        )


def _idle(
    attrs: Mapping[str, Any], low: float, first: Scaling | None, *, keda: bool, holds: bool
) -> Idle | None:
    """Return how the last pods go, or None when some always stay."""
    if not keda:
        # A plain HPA may go to zero where the cluster allows it, by its own window.
        return (
            Idle(value_of("hpa.scale_down_window_s"), poll=value_of("hpa.period_s"))
            if low <= 0
            else None
        )
    if low > 0 and number(attrs.get("idle_replicas")) != 0:
        return None
    metrics = mappings(attrs.get("scaling_metrics"))
    if metrics and all(_of_pods(m) for m in metrics):
        return None  # KEDA's CPU and memory triggers can't start a first pod
    wait, poll = number(attrs.get("scaling_cooldown")), number(attrs.get("scaling_poll"))
    main = next((m for m in metrics if "activation" in m), {})
    factor = 1.0
    if first is not None and first.target and number(main.get("value")):
        factor = first.target / (number(main.get("value")) or 1.0)
    # The add-on tells KEDA of the first request; nobody has to look.
    looks = value_of("keda.http_stream_s") if holds else value_of("keda.poll_s")
    return Idle(
        after=wait if wait is not None else value_of("keda.cooldown_s"),
        wakes_at=(number(main.get("activation")) or 0.0) * factor,
        poll=poll if poll is not None and not holds else looks,
        holds=holds,
    )


def _of_pods(metric: Mapping[str, Any]) -> bool:
    return str(metric.get("kind")).startswith(("cpu", "memory"))


def _resized_in(attrs: Mapping[str, Any]) -> tuple[list[str], str]:
    """Return what a VerticalPodAutoscaler changes in a pod's containers, and within what sizes."""
    policies = {str(p.get("container")): p for p in mappings(attrs.get("resize_policies"))}
    names = [str(c.get("name")) for c in mappings(attrs.get("containers"))] or [EVERY_CONTAINER]
    usual: Mapping[str, Any] = policies.get(EVERY_CONTAINER, {"resizes": ["cpu", "memory"]})
    kinds: set[str] = set()
    sizes: list[str] = []
    for name in names:
        policy = policies.get(name, usual)
        own = [str(v) for v in policy.get("resizes") or []]
        kinds.update(own)
        for kind in own:
            low, high = number(at(policy, "least", kind)), number(at(policy, "most", kind))
            unit = "CPU" if kind == "cpu" else "GiB"
            if high is not None:
                bounds = f"{low:g} to {high:g}" if low is not None else f"up to {high:g}"
                sizes.append(f"{name} {bounds} {unit}")
    return sorted(kinds), f" ({', '.join(sizes)})" if sizes else ""


_WHEN: Final[Mapping[str, str]] = {
    "Initial": "when a pod starts",
    "InPlace": "while it runs, without a restart",
    "InPlaceOrRecreate": "while it runs, with a new pod where that doesn't work",
}
"""When a VerticalPodAutoscaler applies a new size; other modes evict the pod for it."""


def resized(attrs: Mapping[str, Any]) -> Iterator[Unread]:
    """Yield what a VerticalPodAutoscaler changes that the simulation doesn't."""
    source = text(attrs.get("resized_by"))
    if source is None:
        return
    mode = text(attrs.get("resize_mode")) or "Recreate"
    kinds, within = _resized_in(attrs)
    if mode == "Off" or not kinds:
        return  # it only recommends
    when = _WHEN.get(mode, "while it runs, each time with a new pod in the place of the old one")
    names = " and ".join("CPU" if k == "cpu" else k for k in kinds)
    yield Unread(
        "a VerticalPodAutoscaler",
        f"it changes what the pods ask for in {names} {when} (mode {mode}){within}, from what "
        "they used over days; the pods here keep the size of the code",
        source,
    )
    scaled = {
        "cpu" if str(m.get("kind")).startswith("cpu") else "memory"
        for m in mappings(attrs.get("scaling_metrics"))
        if _of_pods(m)
    }
    both = sorted(scaled & set(kinds))
    if both and "scaled_by" in attrs:
        names = " and ".join("CPU" if k == "cpu" else k for k in both)
        yield Unread(
            "a VerticalPodAutoscaler beside the autoscaler",
            f"both go by {names}: each new size changes the percentage the other one follows, "
            "and Kubernetes advises against it",
            source,
        )


def autoscaled(address: str, links: Links) -> Scaling | None:
    """Return the limits and rules that the cluster's autoscaler gives a workload."""
    attrs = links.attrs(address)
    high = number(attrs.get("max_replicas"))
    if "scaled_by" not in attrs:
        return None
    if "scaling_jobs" in attrs:
        return _jobs(attrs, list(resized(attrs)))
    if "scaling_knative" in attrs:
        return knative_scaling(attrs, list(resized(attrs)))
    source = text(attrs.get("scaled_by"))
    fewest = number(attrs.get("min_replicas"))
    unread: list[Unread] = list(resized(attrs))
    if high is None or (fewest is None and "min_replicas" in attrs):
        why = "its fewest or its most pods are not known"
        count = number(attrs.get("replicas")) or 1.0
        unread.append(Unread("the pod autoscaler", why, source))
        return joined(replace(hpa_defaults(count, count), source=source), (), (), unread)
    low = max(fewest if fewest is not None else 1.0, 0.0)
    keda = _is(links, source, _KEDA) or (source or "").startswith(_KEDA)
    base = replace(
        hpa_defaults(max(low, 1.0), high),
        source=source,
        one_by_one=attrs.get("one_by_one") is True,
    )
    if keda:
        base = replace(base, name="KEDA")
    # The add-on's own proxy keeps requests until a pod is there; a Service just refuses them.
    holds = attrs.get("scaling_holds") is True
    holds = holds or _is(links, source, ("kubernetes_http_scaled_object",))
    base = _behaves(base, attrs.get("scaling_behavior"))
    rivals = attrs.get("scaled_by_all")
    if isinstance(rivals, list) and len(rivals) > 1:
        named = ", ".join(str(r) for r in rivals)
        why = f"{named} all name this workload; the controller stops scaling when several do"
        unread.append(Unread("more than one autoscaler", why, source))
        return joined(base, (), (), unread)
    plans: list[Plan] = []
    for found in _by_the_clock(attrs, source):
        if isinstance(found, Plan):
            plans.append(found)
        else:
            unread.append(found)
    room = number(attrs.get("quota_pods"))
    if room is not None and room < high:
        why = (
            f"{text(attrs.get('quota_by'))} lets {room:g} pods of it start while the others of its "
            f"namespace have their fewest; the autoscaler may ask for {high:g}"
        )
        unread.append(Unread("the last pods of the autoscaler", why, source))
        high = max(room, low, 1.0)
        base = replace(base, max=high)
    if high < low:
        unread.append(
            Unread("the pod autoscaler", "its most pods are fewer than its fewest", source)
        )
        return joined(replace(base, max=base.min), (), (), unread)
    rules = _rules(base, attrs, unread, keda=keda)
    if keda and low <= 0 and rules and all(r.metric in ("cpu", "memory") for r in rules):
        why = (
            "it has only CPU or memory triggers and may go to zero pods, which KEDA refuses; one "
            "pod is taken as the fewest (minReplicaCount: 1)"
        )
        unread.append(Unread("the way to zero pods", why, source))
    idle = _idle(attrs, low, rules[0] if rules else None, keda=keda, holds=holds)
    if high <= base.min and idle is None and not plans:
        return None if len(unread) == 0 else joined(base, (), (), unread)
    return joined(replace(base, idle=idle), rules, plans, unread)


def _jobs(attrs: Mapping[str, Any], unread: list[Unread]) -> Scaling | None:
    """Return how KEDA starts Jobs for messages."""
    source, given = text(attrs.get("scaled_by")), mapping(attrs.get("scaling_jobs"))
    low, high = number(attrs.get("min_replicas")), number(attrs.get("max_replicas"))
    if low is None or high is None:
        why = "its fewest or its most Jobs are not known"
        return joined(Scaling("KEDA jobs", 1, 1, source=source), (), (),
                      [*unread, Unread("the scaling of Jobs", why, source)])  # fmt: skip
    poll = number(attrs.get("scaling_poll"))
    base = Scaling(
        name="KEDA jobs",
        min=min(low, high),
        max=high,
        period=poll if poll is not None else value_of("keda.poll_s"),
        facts=("keda.poll_s",) if poll is None else (),
        source=source,
        whole_group=True,
    )
    rules: list[Scaling] = []
    for metric in mappings(attrs.get("scaling_metrics")):
        found = follows(metric, attrs)
        name = str(metric.get("name") or metric.get("kind"))
        if isinstance(found, str):
            unread.append(Unread("a trigger of the Jobs", found, source))
        elif found.metric not in ("queue", "backlog"):
            why = f"{name} doesn't count messages, and a Job here is started for messages"
            unread.append(Unread("a trigger of the Jobs", why, source))
        elif rules:
            why = f"{name} is beside another one, and the load has one queue for them"
            unread.append(Unread("a trigger of the Jobs", why, source))
        else:
            wakes = number(metric.get("activation")) or 0.0
            strategy = _STRATEGIES.get(str(given.get("strategy")), "default")
            running = number(given.get("running_share"))
            if strategy == "custom" and running is None:
                strategy = "default"  # as KEDA does without a percentage that it can read
            jobs = Jobs(
                strategy,
                number(given.get("deduction")) or 0.0,
                running if running is not None else 1.0,
                max(found.target, 1.0),
            )
            idle = Idle(0.0, wakes, base.period, holds=True)
            rules.append(replace(base, metric=found.metric, target=found.target, jobs=jobs,
                                 idle=idle, measures=name))  # fmt: skip
    found_all = joined(base, rules, (), unread)
    return replace(found_all, idle=rules[0].idle) if found_all and rules else found_all


_STRATEGIES: Final[Mapping[str, Literal["default", "accurate", "custom", "eager"]]] = {
    "default": "default",
    "accurate": "accurate",
    "custom": "custom",
    "eager": "eager",
}


def _is(links: Links, address: str | None, kinds: tuple[str, ...]) -> bool:
    resource = links.graph.resources.get(address or "")
    return resource is not None and resource.type in kinds


def _age(metric: ScalingMetric, base: Scaling) -> float:
    """Return how old a figure is: the kubelet works out CPU and memory, the pods the others."""
    return base.delay if metric in ("cpu", "memory") else value_of("hpa.pod_metric_delay_s")


def _rules(
    base: Scaling, attrs: Mapping[str, Any], unread: list[Unread], *, keda: bool
) -> list[Scaling]:
    source = base.source
    formula = text(attrs.get("scaling_formula"))
    if formula is not None:
        why = f"its triggers are joined by the formula {formula!r}"
        unread.append(Unread("the metrics of the pod autoscaler", why, source))
        return []
    rules: list[Scaling] = []
    for metric in mappings(attrs.get("scaling_metrics")):
        if metric.get("kind") == "cron":
            continue
        found = follows(metric, attrs)
        if isinstance(found, str):
            unread.append(Unread("a metric of the pod autoscaler", found, source))
            continue
        if found.note is not None:
            unread.append(Unread("a metric of the pod autoscaler", found.note, source))
        window = number(metric.get("window")) or found.window
        # A cached figure is as old as KEDA's last look.
        poll = number(attrs.get("scaling_poll")) or value_of("keda.poll_s")
        cached = metric.get("cached") is True
        rules.append(
            replace(
                base,
                period=max(base.period, poll) if cached else base.period,
                window=window,
                metric=found.metric,
                target=found.target,
                whole_group=found.group,
                measures=str(metric.get("name") or metric.get("kind")),
                # The length of a queue is asked for when the autoscaler looks, not kept.
                delay=0.0
                if keda and found.metric in ("queue", "backlog")
                else _age(found.metric, base),
            )
        )
    place = {name: n for n, name in enumerate(_FIRST)}
    return sorted(rules, key=lambda r: place.get(r.metric, len(place)))
