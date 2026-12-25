"""Questions about the cluster that Kubernetes objects run on, when no code declares one."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Final

from stackweight.define.model import Choice, Question
from stackweight.define.phrases import slug
from stackweight.kubernetes.choice import scope_of
from stackweight.kubernetes.pools import CLUSTER_TYPES
from stackweight.kubernetes.services import CLOUD_OF, OWN_HARDWARE, SELF_MANAGED
from stackweight.kubernetes.states import CHOICE_TYPE
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource

__all__ = ["cluster_answers", "cluster_questions"]

_SERVICES: Final = (
    Choice("eks", "Amazon EKS"),
    Choice("aks", "Azure AKS"),
    Choice("gke", "Google GKE"),
    Choice(SELF_MANAGED, "A cluster of our own"),
)
_MACHINES: Final = (
    Choice("aws", "Machines on AWS"),
    Choice("azure", "Machines on Azure"),
    Choice("gcp", "Machines on Google Cloud"),
    Choice(OWN_HARDWARE, "Hardware of our own"),
)
_REGIONS: Final[Mapping[str, str]] = {"aws": "us-east-1", "azure": "eastus", "gcp": "us-central1"}
_NODES: Final[Mapping[str, str]] = {
    "aws": "m7i.large",
    "azure": "Standard_D4s_v5",
    "gcp": "e2-standard-4",
}
_NODES_WHY: Final = (
    "Pods take room on nodes, and nodes are what you pay for. {also} pays for each pod instead."
)
_PER_POD: Final[Mapping[str, str]] = {"aws": "fargate", "gcp": "autopilot"}
_OWN: Final = (
    ("node_cpu", "How many cores does one of your machines have?", "16"),
    ("node_memory_gib", "How much memory does one have, in GiB?", "64"),
    ("node_monthly_usd", "What does one cost a month, in US dollars?", None),
)
_OWN_NAMES: Final = tuple(setting for setting, _, _ in _OWN)


def _choices(stack: ParsedStack) -> Iterator[tuple[str, str, Resource]]:
    """Yield each set of objects without a cluster: its name, its folder and what is known."""
    roots = {d.name: d.root for d in stack.deployments}
    owners = {
        scope_of(r): r.deployment
        for r in stack.resources
        if r.provider == "kubernetes" and r.type != CHOICE_TYPE and r.deployment is not None
    }
    first = stack.deployments[0].name if stack.deployments else "base"
    for resource in stack.resources:
        if resource.type == CHOICE_TYPE:
            name = resource.deployment or owners.get(scope_of(resource), first)
            yield name, roots.get(name, "."), resource


def _open(resource: Resource) -> set[str]:
    return {name for name, value in resource.attributes.items() if value.is_unknown}


def _region(stack: ParsedStack, cloud: str) -> str:
    """Return the region most of the system is in on a cloud, or a common one."""
    found = Counter(
        r.placement.region.value
        for r in stack.resources
        if r.provider == cloud and isinstance(r.placement.region.value, str)
    )
    found.pop("global", None)
    return str(found.most_common(1)[0][0]) if found else _REGIONS[cloud]


def _home(stack: ParsedStack) -> str:
    clouds = Counter(r.provider for r in stack.resources if r.provider in _REGIONS)
    return clouds.most_common(1)[0][0] if clouds else "aws"


def cluster_questions(stack: ParsedStack, answers: Mapping[str, str]) -> list[Question]:
    """Return what is not known about clusters, given what was answered so far."""
    out: list[Question] = []
    for name, _, resource in _choices(stack):
        key = slug(name)
        gap = f"what {name} runs on"
        unknown = _open(resource)
        if "cluster" in unknown:
            there = [r for r in stack.resources if r.type in CLUSTER_TYPES and r.mode == "managed"]
            options = tuple(Choice(r.address, r.address) for r in there)
            out.append(
                Question(
                    f"{key}.cluster",
                    f"Which cluster does {name} run on?",
                    "The code has several clusters and does not say which one these objects are "
                    "applied to. Their nodes, network and region decide the price.",
                    "choice",
                    options[0].value if options else None,
                    options,
                    gap,
                )
            )
            continue
        cloud = resource.attributes["cloud"].value if "cloud" in resource.attributes else None
        if "cloud" in unknown:
            service = Question(
                f"{key}.service",
                f"What does {name} run on?",
                "Manifests name no cloud. Without one, no node, disk or load balancer has a price.",
                "choice",
                {"aws": "eks", "azure": "aks", "gcp": "gke"}[_home(stack)],
                _SERVICES,
                gap,
            )
            out.append(service)
            chosen = answers.get(service.key, service.suggestion or "")
            cloud = CLOUD_OF.get(chosen)
            if cloud is None:
                machines = Question(
                    f"{key}.machines",
                    "Where are its machines?",
                    "It decides which price list is used for them.",
                    "choice",
                    _home(stack),
                    _MACHINES,
                    gap,
                )
                out.append(machines)
                cloud = answers.get(machines.key, machines.suggestion or "")
        if cloud == OWN_HARDWARE:
            out += [
                Question(
                    f"{key}.{setting}",
                    ask,
                    "No price list knows your machines.",
                    "number",
                    suggestion,
                    gap=gap,
                    optional=suggestion is None,
                )
                for setting, ask, suggestion in _OWN
            ]
            continue
        if not isinstance(cloud, str) or cloud not in _REGIONS:
            continue
        if "region" in unknown:
            out.append(
                Question(
                    f"{key}.region",
                    f"Which region is {name} in?",
                    "Prices differ from region to region, and traffic between regions is charged.",
                    "text",
                    _region(stack, cloud),
                    gap=gap,
                )
            )
        if "node_type" in unknown:
            also = _PER_POD.get(cloud)
            why = (
                _NODES_WHY.format(also=also.capitalize()) if also else _NODES_WHY.partition(" {")[0]
            )
            out.append(
                Question(
                    f"{key}.node_type",
                    "What kind of machine are its nodes?",
                    why,
                    "text",
                    _NODES[cloud],
                    gap=gap,
                )
            )
    return out


def cluster_answers(stack: ParsedStack, answers: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """Return what was answered about clusters, by the folder of the objects.

    The names are those of ``--cluster``: ``{"k8s/feed": {"service": "eks", "region": ...}}``.
    """
    out: dict[str, dict[str, str]] = {}
    questions = {q.key for q in cluster_questions(stack, answers)}
    for name, root, _ in _choices(stack):
        given: dict[str, str] = {}
        for setting in ("cluster", "service", "machines", "region", "node_type", *_OWN_NAMES):
            key = f"{slug(name)}.{setting}"
            if key in questions and answers.get(key):
                given["cloud" if setting == "machines" else setting] = answers[key]
        if given:
            out[root] = given
    return out
