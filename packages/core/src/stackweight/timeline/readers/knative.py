"""How a Knative Service scales with its own autoscaler (KPA).

It looks every two seconds at the average of a minute and divides it by the target. When the last
six seconds ask for twice the pods there are, it goes by those instead and removes nothing until a
minute after the burst. See
https://github.com/knative/serving/blob/main/pkg/autoscaler/scaling/autoscaler.go.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Literal

from stackweight.kubernetes.pods import mapping, mappings
from stackweight.timeline.facts import value_of
from stackweight.timeline.links import number, text
from stackweight.timeline.readers.parts import joined
from stackweight.timeline.scaling import Idle, Limit, Scaling, Unread

__all__ = ["knative_scaling"]


def _figure(settings: Mapping[str, Any], name: str) -> float:
    return number(settings.get(name)) or 0.0


def knative_scaling(attrs: Mapping[str, Any], unread: list[Unread]) -> Scaling | None:
    """Return the two rules of the autoscaler, and when the last pod goes."""
    source = text(attrs.get("scaled_by"))
    settings = mapping(attrs.get("scaling_knative"))
    low, high = number(attrs.get("min_replicas")) or 0.0, number(attrs.get("max_replicas"))
    metric = next(iter(mappings(attrs.get("scaling_metrics"))), {})
    target = number(metric.get("value"))
    if high is None or target is None:
        return None
    follows: Literal["requests", "concurrency"] = (
        "requests" if metric.get("kind") == "requests" else "concurrency"
    )
    tick, window = value_of("knative.tick_s"), _figure(settings, "window")
    elsewhere = number(attrs.get("traffic_elsewhere"))
    if elsewhere:
        why = f"{elsewhere:g}% of its requests go to a revision that the code doesn't describe"
        unread.append(Unread("the traffic of a Knative Service", why, source))
    stable = Scaling(
        name="Knative",
        min=max(low, 1.0),
        max=max(high, low),
        metric=follows,
        target=target,
        period=tick,
        window=window,
        window_in=_figure(settings, "delay"),
        out_limits=(Limit(tick, count=1.0, share=_figure(settings, "up") - 1),),
        in_limits=(Limit(tick, share=1 - 1 / _figure(settings, "down")),),
        idle=Idle(_figure(settings, "idle"), poll=0.0, holds=True) if low <= 0 else None,
        facts=("knative.tick_s", "knative.window_s", "knative.panic_window_s", "knative.target"),
        source=source,
        measures="requests a second" if follows == "requests" else "requests at once",
    )
    panic = replace(
        stable,
        window=_figure(settings, "panic_window"),
        panic=_figure(settings, "panic"),
        panic_for=window,
        measures=f"{stable.measures}, in a burst",
    )
    return joined(stable, (stable, panic), (), unread)
