"""What a Lambda function keeps ready ahead of its load, and how fast a queue makes it grow."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.aws import application
from stackweight.timeline.scaling import Scaling, Unread

__all__ = ["Kept", "QueuePace", "kept_ready", "queue_pace", "usual_pace"]

_CONFIG: Final = "aws_lambda_provisioned_concurrency_config"
_PLACES: Final = ("aws_lambda_alias", "aws_lambda_version")
_DIMENSION: Final = "lambda:function:ProvisionedConcurrency"


@dataclass(frozen=True, slots=True)
class Kept:
    """Environments that are prepared before requests come (provisioned concurrency).

    Attributes:
        count: How many at the start.
        scaling: How that number changes, where the code has a scalable target for it.
        paid_by: The resources whose price is theirs.
        unread: What of it could not be used.
    """

    count: float
    scaling: Scaling | None = None
    paid_by: tuple[str, ...] = ()
    unread: tuple[Unread, ...] = ()
    facts: tuple[str, ...] = ("lambda.provisioned_ready_s", "lambda.provisioned_per_min")


@dataclass(frozen=True, slots=True)
class QueuePace:
    """How many runs at once a queue starts with, adds and reaches.

    Attributes:
        start: Runs at once when it starts to be read.
        per_min: Runs it adds in a minute.
        most: The most runs at once.
        limit: What sets that maximum, in words; empty for Lambda's own.
        facts: Ids of the facts it rests on.
    """

    start: float
    per_min: float
    most: float
    limit: str = ""
    facts: tuple[str, ...] = ("lambda.sqs_start", "lambda.sqs_add_per_min")


def _places(function: str, links: Links) -> list[str]:
    """Return the aliases and versions of a function."""
    return links.users_of(function, *_PLACES)


def _configs(function: str, places: list[str], links: Links) -> Iterator[str]:
    """Yield what sets provisioned concurrency on a function, by reference or by its name."""
    found = {c for a in (function, *places) for c in links.users_of(a, _CONFIG)}
    name = text(links.attrs(function).get("function_name"))
    if name is not None:
        found.update(links.by_text(_CONFIG, "function_name").get(name, ()))
    yield from sorted(found)


def kept_ready(function: str, links: Links) -> Kept | None:
    """Return the environments a function keeps ready, or None when it keeps none."""
    places = _places(function, links)
    configs = list(_configs(function, places, links))
    counts: list[float] = []
    unread: list[Unread] = []
    for config in configs:
        count = number(links.attrs(config).get("provisioned_concurrent_executions"))
        if count is None:
            unread.append(Unread("provisioned concurrency", "its number is not known", config))
        else:
            counts.append(count)
    rule = application(
        function,
        links,
        "scaling of provisioned concurrency",
        _DIMENSION,
        near=(*places, *configs),
        name_in="function_name",
    )
    if rule is None and not counts:
        return Kept(0.0, unread=tuple(unread)) if unread else None
    if rule is not None:
        if not configs:
            why = "no provisioned concurrency is in the code beside its scaling, so it has no price"
            unread.append(Unread("the cost of provisioned concurrency", why, rule.source))
        if len(places) > 1 and len(configs) > 1:
            why = "requests are taken to share all of it, and the first policy changes all of it"
            unread.append(Unread("provisioned concurrency on several aliases", why, function))
    return Kept(
        sum(counts) if counts else (rule.min if rule is not None else 0.0),
        rule,
        tuple(configs),
        tuple(unread),
    )


def usual_pace() -> QueuePace:
    """Return Lambda's own pace, for a reader without settings."""
    return QueuePace(
        value_of("lambda.sqs_start"), value_of("lambda.sqs_add_per_min"), value_of("lambda.sqs_max")
    )


def queue_pace(function: str, links: Links) -> QueuePace:
    """Return how fast the runs that read a queue grow, by the settings of its reader.

    Several readers of one function each have their own; here they add up.
    """
    usual = usual_pace()
    found: list[QueuePace] = []
    for mapping in links.users_of(function, "aws_lambda_event_source_mapping"):
        own = links.attrs(mapping)
        pollers = at(own, "provisioned_poller_config")
        limit = number(at(own, "scaling_config", "maximum_concurrency"))
        if pollers is not None:
            each = value_of("lambda.runs_per_poller")
            low = number(at(pollers, "minimum_pollers")) or value_of("lambda.pollers_min")
            high = number(at(pollers, "maximum_pollers")) or value_of("lambda.pollers_max")
            facts = ("lambda.runs_per_poller", "lambda.pollers_add_per_min")
            quick = value_of("lambda.pollers_add_per_min")
            name = "maximum of its event pollers"
            found.append(QueuePace(low * each, quick, max(low, high) * each, name, facts))
        elif limit is not None and limit > 0:
            name = "maximum concurrency of its queue"
            found.append(replace(usual, start=min(usual.start, limit), most=limit, limit=name))
        else:
            found.append(replace(usual, facts=(*usual.facts, "lambda.sqs_max")))
    if not found:
        return replace(usual, facts=())
    limits = [p.limit for p in found if p.limit]
    return QueuePace(
        sum(p.start for p in found),
        sum(p.per_min for p in found),
        sum(p.most for p in found),
        limits[0] if len(limits) == len(found) else "",
        tuple(dict.fromkeys(f for p in found for f in p.facts)),
    )
