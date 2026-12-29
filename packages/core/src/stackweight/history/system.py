"""One system out of any number of deployments, whatever each is written in and runs on.

A deployment is one root of one framework: a Terraform folder, a CloudFormation template, the
Kubernetes manifests of one service. :func:`assemble` puts them together: it names them, joins
what one uses of another (:mod:`stackweight.history.links`) and finds what two of them both
declare (:mod:`stackweight.history.overlaps`), which is counted once.

What a deployment is for is decided here and nowhere else (:data:`DEFAULT_ROLE`): it is a part
of the live system and adds to its total, unless somebody marks it as a copy. A copy (staging,
a test environment) has a total and a load of its own, never added to the live one. A folder
called ``staging`` is only a hint: :func:`suggest_copies` passes it on and changes nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath, PurePosixPath
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.history.links import find_links
from stackweight.history.matching import local_address
from stackweight.history.overlaps import BOTH, find_overlaps
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    Deployment,
    Framework,
    InventoryStats,
    ParsedStack,
    StackWarning,
)
from stackweight.models.resource import ProviderName, Resource
from stackweight.version import __version__

__all__ = [
    "BASE",
    "BOTH",
    "DEFAULT_ROLE",
    "CopySuggestion",
    "Part",
    "Role",
    "SystemSettings",
    "aliases",
    "arrange",
    "assemble",
    "copies",
    "copy_stack",
    "deployment_stack",
    "joined_stack",
    "live_stack",
    "renamed_stack",
    "short_names",
    "suggest_copies",
    "unprefixed",
    "with_roots",
]

type Role = Literal["live", "copy"]
type Platform = Literal["eks", "aks", "gke", "self_managed"]

DEFAULT_ROLE: Final[Role] = "live"
"""What a deployment is until somebody says otherwise: a part of the system that runs for real."""

BASE: Final = "base"
"""The name of the first deployment."""

_COPY_WORDS: Final = frozenset(
    {"staging", "stage", "stg", "dev", "develop", "development", "test", "testing", "qa", "uat"}
    | {"sandbox", "preview", "preprod", "pre-prod", "demo", "nonprod", "non-prod"}
)
_PLAIN_FOLDERS: Final = frozenset(
    {"terraform", "ansible", "cloudformation", "cdk", "bicep", "arm", "kubernetes", "k8s", "helm"}
    | {"infra", "infrastructure", "deploy", "deployment", "iac", "envs", "environments", "src"}
    | {"stacks", "templates", "manifests", "overlays", "live", "cdk.out", "charts"}
)
"""Folders named after how things are deployed, not after what is."""
_PLAIN_FILES: Final = frozenset({"template", "main", "stack", "azuredeploy", "index", "app"})
_CLUSTERS: Final[Mapping[str, Platform]] = {
    "aws_eks_cluster": "eks",
    "azurerm_kubernetes_cluster": "aks",
    "google_container_cluster": "gke",
}


class SystemSettings(BaseModel):
    """What people decided about the deployments of a project.

    Attributes:
        roles: ``live`` or ``copy`` by deployment; the others have :data:`DEFAULT_ROLE`.
        copy_of: The deployment a copy stands for, when it is one and not the whole system.
        order: Deployment names, the first being the base. An overlap belongs to the first
            deployment that declares it; names not listed come after, by folder.
        owners: Which deployment owns a thing two of them declare, by either address, or
            :data:`BOTH` when they are two things after all.
        clusters: The cluster a Kubernetes deployment runs on, by deployment: an address in the
            system, or ``eks``, ``aks``, ``gke`` or ``self_managed``.
        names: Deployment names by root folder or file.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    roles: dict[str, Role] = Field(default_factory=dict)
    copy_of: dict[str, str] = Field(default_factory=dict)
    order: list[str] = Field(default_factory=list)
    owners: dict[str, str] = Field(default_factory=dict)
    clusters: dict[str, str] = Field(default_factory=dict)
    names: dict[str, str] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Part:
    """One deployment as it was read.

    Attributes:
        name: Its name; found from its folder when ``None``.
        root: The folder or file it was read from, relative to the project.
        stack: What was read.
        kept_from: The version it is carried over from, when it could not be read this time.
    """

    name: str | None
    root: str
    stack: ParsedStack
    kept_from: str | None = None


@dataclass(frozen=True, slots=True)
class CopySuggestion:
    """A deployment that looks like a test or staging copy.

    Attributes:
        name: The deployment.
        copy_of: The deployment it looks like a copy of, or ``None`` for the system.
        reason: Why, in plain words.
    """

    name: str
    copy_of: str | None
    reason: str


# -- names -------------------------------------------------------------------------------------


def _copy_word(root: str) -> str | None:
    """Return the word in a path that says it is not the real thing, if there is one."""
    path = PurePosixPath(root)
    for part in reversed(path.parts):
        stem = part.partition(".")[0].lower()
        for word in (stem, *re.split(r"[-_]", stem)):
            if word in _COPY_WORDS:
                return word
    return None


def _folder_name(root: str, framework: Framework) -> list[str]:
    """Return names for a root, the shortest that says something first."""
    path = PurePosixPath(root)
    parts = [p for p in path.parts if p not in (".", "/")]
    if parts and PurePosixPath(parts[-1]).suffix:
        stem = parts[-1].partition(".")[0]
        parts = [*parts[:-1], stem] if stem.lower() not in _PLAIN_FILES else parts[:-1]
    plain = [re.sub(r"[^A-Za-z0-9_-]+", "-", p).strip("-").lower() for p in parts]
    plain = [p for p in plain if p]
    telling = [p for p in plain if p not in _PLAIN_FOLDERS] or plain
    out = ["-".join(telling[-n:]) for n in range(1, len(telling) + 1)]
    return [*out, *(f"{n}-{framework}" for n in out[:1]), framework]


@dataclass(frozen=True, slots=True)
class _Root:
    name: str | None
    root: str
    framework: Framework
    size: int


def _names(roots: Sequence[_Root], settings: SystemSettings) -> list[str]:
    """Return a unique name for each root; the base is the largest that is no copy."""
    given: list[str | None] = []
    taken: set[str] = set()
    for root in roots:
        name = root.name or settings.names.get(f"{root.framework}:{root.root}")
        name = name or settings.names.get(root.root)
        given.append(name if name not in taken else None)
        if given[-1] is not None:
            taken.add(str(given[-1]))
    if BASE not in taken:
        free = [i for i, name in enumerate(given) if name is None]
        real = [i for i in free if _copy_word(roots[i].root) is None]
        if free:
            chosen = min(real or free, key=lambda i: (-roots[i].size, i))
            given[chosen] = BASE
            taken.add(BASE)
    out: list[str] = []
    for root, name in zip(roots, given, strict=True):
        if name is None:
            options = _folder_name(root.root, root.framework)
            name = next((o for o in options if o not in taken), None)
            if name is None:
                name = next(n for i in range(2, 10_000) if (n := f"{options[0]}-{i}") not in taken)
            taken.add(name)
        out.append(name)
    return out


def _order(deployments: list[Deployment], settings: SystemSettings) -> list[Deployment]:
    listed = {name: i for i, name in enumerate(settings.order)}
    return sorted(
        deployments,
        key=lambda d: (listed.get(d.name, len(listed)), d.name != BASE, d.root, d.name),
    )


# -- putting together --------------------------------------------------------------------------


def renamed_stack(stack: ParsedStack, rename: Callable[[str], str]) -> ParsedStack:
    """Return the stack with every address passed through ``rename``."""
    resources = [
        r.model_copy(
            update={
                "address": rename(r.address),
                "derived_from": rename(r.derived_from) if r.derived_from else None,
            }
        )
        for r in stack.resources
    ]
    edges = [
        e.model_copy(update={"source": rename(e.source), "target": rename(e.target)})
        for e in stack.edges
    ]
    unknowns = [
        u.model_copy(update={"address": rename(u.address)}) if u.address else u
        for u in stack.unknowns
    ]
    outputs = [
        o.model_copy(update={"targets": [rename(t) for t in o.targets]}) for o in stack.outputs
    ]
    states = [
        s.model_copy(update={"read_by": rename(s.read_by)}) if s.read_by else s
        for s in stack.states
    ]
    return stack.model_copy(
        update={
            "resources": resources,
            "edges": edges,
            "unknowns": unknowns,
            "outputs": outputs,
            "states": states,
        }
    )


def _prefixer(framework: Framework, name: str) -> Callable[[str], str]:
    """Put a deployment's name in front of its addresses, after the framework's own prefix."""
    head = f"{framework}."

    def rename(address: str) -> str:
        if address.startswith(head):
            return f"{head}{name}:{address.removeprefix(head)}"
        return f"{name}:{address}"

    return rename


def _framework(stack: ParsedStack) -> Framework:
    if stack.deployments:
        return stack.deployments[0].framework
    if stack.stack_kind != "mixed":
        return stack.stack_kind
    return stack.frameworks[0] if stack.frameworks else "terraform"


def _split(part: Part) -> list[Part]:
    """Return a part that was read as several deployments as that many parts."""
    found = part.stack.deployments
    if len(found) < 2:
        return [part]
    out = []
    for d in found:
        root = d.root if part.root in ("", ".") else f"{part.root}/{d.root}".removesuffix("/.")
        name = part.name if d.name == BASE else d.name
        stack = _only(part.stack, d.name)
        out.append(Part(name, root, stack, part.kept_from or d.kept_from))
    return out


def _only(stack: ParsedStack, name: str) -> ParsedStack:
    """Return the resources of one deployment as a stack of its own."""
    resources = [r for r in stack.resources if r.deployment == name]
    kept = {r.address for r in resources}
    own = [d for d in stack.deployments if d.name == name]
    return stack.model_copy(
        update={
            "resources": resources,
            "edges": [e for e in stack.edges if e.source in kept and e.target in kept],
            "unknowns": [u for u in stack.unknowns if u.address is None or u.address in kept],
            "outputs": [o for o in stack.outputs if o.deployment in (None, name)],
            "states": [s for s in stack.states if s.deployment in (None, name)],
            "environments": [e for e in stack.environments if e.deployment in (None, name)],
            "warnings": [w for w in stack.warnings if w.deployment in (None, name)],
            "deployments": own,
            "stack_kind": own[0].framework if own else stack.stack_kind,
            "frameworks": [own[0].framework] if own else stack.frameworks,
            "links": [],
            "overlaps": [],
        }
    )


def assemble(
    parts: Sequence[Part], settings: SystemSettings, clock: Callable[[], datetime]
) -> ParsedStack:
    """Put deployments read one by one together into one system.

    The first deployment of a framework keeps its addresses. Every other one gets its name in
    front of them (``photos:aws_instance.api``), so an address never means two things and does
    not change when a third deployment comes along.

    Args:
        parts: The deployments. One that was read as several (a folder with two roots) counts
            as that many.
        settings: What people decided about them.
        clock: Returns the time the system is put together.

    Raises:
        ValueError: ``parts`` is empty.
    """
    if not parts:
        msg = "a system needs at least one deployment"
        raise ValueError(msg)
    flat = [p for part in parts for p in _split(part)]
    roots = [
        _Root(p.name, p.root or ".", _framework(p.stack), _managed(p.stack.resources)) for p in flat
    ]
    names = _names(roots, settings)
    deployments = _order(
        [
            Deployment(
                name=n,
                root=r.root,
                framework=r.framework,
                kept_from=p.kept_from,
                environment=p.stack.deployments[0].environment if p.stack.deployments else None,
            )
            for n, r, p in zip(names, roots, flat, strict=True)
        ],
        settings,
    )
    by_name = dict(zip(names, flat, strict=True))
    seen: set[Framework] = set()
    stacks: list[ParsedStack] = []
    for deployment in deployments:
        stack = by_name[deployment.name].stack
        if deployment.framework in seen:
            stack = renamed_stack(stack, _prefixer(deployment.framework, deployment.name))
        seen.add(deployment.framework)
        stacks.append(_belonging(stack, deployment.name))
    return arrange(_joined(stacks, deployments, clock()), settings)


def unprefixed(stack: ParsedStack, deployment: Deployment) -> ParsedStack:
    """Return one deployment's stack with its addresses as they are when it stands alone."""
    head = "" if deployment.framework == "terraform" else f"{deployment.framework}."
    starts = tuple(f"{head}{text}:" for text in (deployment.name, deployment.root))
    resources = stack.resources
    found = next(
        (s for s in starts if resources and all(r.address.startswith(s) for r in resources)), None
    )
    if found is None:
        return stack
    return renamed_stack(stack, lambda a: head + a.removeprefix(found))


def deployment_stack(stack: ParsedStack, name: str) -> ParsedStack:
    """Return one deployment of a system as a stack, under the addresses it has there."""
    return _only(stack, name) if len(stack.deployments) > 1 else stack


def joined_stack(parts: Sequence[tuple[Deployment, ParsedStack]], at: datetime) -> ParsedStack:
    """Join deployments that already have names and addresses of a system.

    An address two of them use gets the later one's name in front.
    """
    seen: set[str] = set()
    stacks: list[ParsedStack] = []
    for deployment, stack in parts:
        if any(r.address in seen for r in stack.resources):
            stack = renamed_stack(
                unprefixed(stack, deployment), _prefixer(deployment.framework, deployment.name)
            )
        seen.update(r.address for r in stack.resources)
        stacks.append(_belonging(stack, deployment.name) if len(parts) > 1 else stack)
    return _joined(stacks, [d for d, _ in parts], at)


def _managed(resources: Iterable[Resource]) -> int:
    return sum(r.mode == "managed" for r in resources)


def _belonging(stack: ParsedStack, name: str) -> ParsedStack:
    def mark[M: BaseModel](items: list[M]) -> list[M]:
        return [i.model_copy(update={"deployment": name}) for i in items]

    return stack.model_copy(
        update={
            "resources": mark(stack.resources),
            "outputs": mark(stack.outputs),
            "states": mark(stack.states),
            "environments": mark(stack.environments),
            "warnings": mark(stack.warnings),
        }
    )


def _joined(stacks: list[ParsedStack], deployments: list[Deployment], at: datetime) -> ParsedStack:
    frameworks = list(dict.fromkeys(d.framework for d in deployments))
    warnings = {w.model_dump_json(): w for s in stacks for w in s.warnings}
    unknowns = {u.model_dump_json(): u for s in stacks for u in s.unknowns}
    inventory = InventoryStats(
        files_total=sum(s.inventory.files_total for s in stacks),
        files_parsed=sum(s.inventory.files_parsed for s in stacks),
        files_skipped=sum(s.inventory.files_skipped for s in stacks),
        config_tasks=sum(s.inventory.config_tasks for s in stacks),
    )
    return ParsedStack(
        schema_version=SCHEMA_VERSION,
        tool_version=__version__,
        stack_kind=frameworks[0] if len(frameworks) == 1 else "mixed",
        frameworks=frameworks,
        deployments=deployments,
        created_at=at,
        resources=sorted((r for s in stacks for r in s.resources), key=lambda r: r.address),
        edges=_sorted_edges(e for s in stacks for e in s.edges),
        unknowns=sorted(
            unknowns.values(), key=lambda u: (u.address or "", u.attribute or "", u.reason)
        ),
        outputs=[o for s in stacks for o in s.outputs],
        states=[x for s in stacks for x in s.states],
        environments=[e for s in stacks for e in s.environments],
        inventory=inventory,
        warnings=sorted(warnings.values(), key=lambda w: (w.code, w.message)),
    )


def _sorted_edges(edges: Iterable[Edge]) -> list[Edge]:
    unique = {(e.source, e.target, e.kind.value, e.attribute or ""): e for e in edges}
    return [unique[k] for k in sorted(unique)]


def with_roots(
    stack: ParsedStack, roots: Mapping[Framework, Sequence[object]], settings: SystemSettings
) -> ParsedStack:
    """Name the deployments of a stack whose roots were read together, and arrange it.

    The addresses already say which root they come from: with several roots of a framework, each
    starts with its root's path (see :mod:`stackweight.parsers.registry`).

    Args:
        stack: The merged stack.
        roots: The paths of each framework's roots.
        settings: What people decided about the deployments.
    """
    found: list[tuple[Framework, str, str]] = []
    for framework, paths in roots.items():
        for path in paths:
            text = path.as_posix() if isinstance(path, PurePath) else str(path)
            head = "" if framework == "terraform" else f"{framework}."
            found.append((framework, text, head if len(paths) == 1 else f"{head}{text}:"))
    # The longest prefix wins, so Terraform's empty one takes what is left.
    ranked = sorted(range(len(found)), key=lambda i: -len(found[i][2]))
    others = tuple(f"{f}." for f in roots if f != "terraform")
    owner: dict[str, int] = {}
    for resource in stack.resources:
        for i in ranked:
            prefix = found[i][2]
            if resource.address.startswith(prefix) and (
                prefix or not resource.address.startswith(others)
            ):
                owner[resource.address] = i
                break
    sizes = Counter(owner[r.address] for r in stack.resources if r.address in owner
                    and r.mode == "managed")  # fmt: skip
    listed = [_Root(None, root, f, sizes[i]) for i, (f, root, _) in enumerate(found)]
    names = _names(listed, settings)
    picked = {e.deployment: e.name for e in stack.environments if e.status == "picked"}
    deployments = [
        Deployment(
            name=n,
            root=r.root,
            framework=r.framework,
            environment=picked.get(f"{r.framework}:{r.root}"),
        )
        for n, r in zip(names, listed, strict=True)
    ]

    def named(address: str) -> str | None:
        for i in ranked:
            prefix = found[i][2]
            if address.startswith(prefix) and (prefix or not address.startswith(others)):
                return names[i]
        return None

    if len(deployments) == 1:
        alone = {
            "deployments": deployments,
            "outputs": [o.model_copy(update={"deployment": None}) for o in stack.outputs],
            "states": [s.model_copy(update={"deployment": None}) for s in stack.states],
            "environments": [e.model_copy(update={"deployment": None}) for e in stack.environments],
            "warnings": [w.model_copy(update={"deployment": None}) for w in stack.warnings],
        }
        return arrange(stack.model_copy(update=alone), settings)
    by_root = {(f, root): n for (f, root, _), n in zip(found, names, strict=True)}
    return arrange(
        stack.model_copy(
            update={
                "deployments": _order(deployments, settings),
                "resources": [
                    r.model_copy(update={"deployment": names[owner[r.address]]})
                    if r.address in owner
                    else r
                    for r in stack.resources
                ],
                "outputs": [_placed(o, by_root) for o in stack.outputs],
                "environments": [_placed(e, by_root) for e in stack.environments],
                "states": [
                    s.model_copy(update={"deployment": named(s.read_by)})
                    if s.read_by
                    else _placed(s, by_root)
                    for s in stack.states
                ],
                "warnings": [_of_deployment(w, deployments) for w in stack.warnings],
            }
        ),
        settings,
    )


def _of_deployment(warning: StackWarning, deployments: Sequence[Deployment]) -> StackWarning:
    """Say which deployment a warning is about: the innermost root that holds its file."""
    if warning.origin is None:
        return warning
    file = PurePosixPath(warning.origin.file)
    holding = [d for d in deployments if d.root == "." or file.is_relative_to(d.root)]
    if not holding:
        return warning
    depth = {d.name: 0 if d.root == "." else len(PurePosixPath(d.root).parts) for d in holding}
    # Two frameworks can share a folder: the longest root wins, then the first one.
    owner = max(holding, key=lambda d: depth[d.name])
    return warning.model_copy(update={"deployment": owner.name})


def _placed[M: BaseModel](item: M, by_root: Mapping[tuple[Framework, str], str]) -> M:
    """Replace the root the registry wrote down (``terraform:infra``) with the deployment."""
    text = getattr(item, "deployment", None)
    if not isinstance(text, str):
        return item
    framework, _, root = text.partition(":")
    for (known, path), name in by_root.items():
        if known == framework and path == root:
            return item.model_copy(update={"deployment": name})
    return item


def arrange(stack: ParsedStack, settings: SystemSettings) -> ParsedStack:
    """Apply what people decided to a system, and find its links and overlaps again.

    Use it when the settings changed and the code did not.
    """
    deployments = [_described(d, stack, settings) for d in _order(stack.deployments, settings)]
    if len(deployments) < 2:
        return stack.model_copy(
            update={"deployments": deployments, "links": [], "overlaps": []}
            if stack.links or stack.overlaps or deployments != stack.deployments
            else {}
        )
    known = {(link.source, link.target, link.attribute) for link in stack.links}
    plain = stack.model_copy(
        update={
            "deployments": deployments,
            # Links found earlier are looked for again, under the settings there are now.
            "edges": [e for e in stack.edges if (e.source, e.target, e.attribute) not in known],
        }
    )
    linked = find_links(plain)
    warnings = [w for w in stack.warnings if w.code not in _OWN_WARNINGS]
    arranged = linked.model_copy(
        update={
            "edges": _sorted_edges(linked.edges),
            "overlaps": find_overlaps(linked, settings.owners, _copy_word),
        }
    )
    warnings += [
        StackWarning(
            code="deployment_looks_like_a_copy",
            message=f"{s.name} counts as part of the live system. {s.reason}. "
            "Mark it as a copy if it is one.",
        )
        for s in suggest_copies(arranged, settings)
    ]
    return arranged.model_copy(
        update={"warnings": sorted(warnings, key=lambda w: (w.code, w.message))}
    )


_OWN_WARNINGS: Final = frozenset({"deployment_looks_like_a_copy"})


def _described(d: Deployment, stack: ParsedStack, settings: SystemSettings) -> Deployment:
    several = len(stack.deployments) > 1
    mine = [r for r in stack.resources if not several or r.deployment == d.name]
    counts: Counter[ProviderName] = Counter(r.provider for r in mine if r.mode == "managed")
    role = settings.roles.get(d.name, DEFAULT_ROLE)
    return d.model_copy(
        update={
            "providers": sorted(counts, key=lambda p: (-counts[p], p)),
            "platform": _platform(d, stack, settings) if d.framework == "kubernetes" else None,
            "role": role,
            "copy_of": settings.copy_of.get(d.name) if role == "copy" else None,
        }
    )


def _platform(d: Deployment, stack: ParsedStack, settings: SystemSettings) -> Platform | None:
    """Return the service a Kubernetes deployment runs on, when it is said or can be only one."""
    given = settings.clusters.get(d.name)
    if given in ("eks", "aks", "gke", "self_managed"):
        return given  # type: ignore[return-value]  # one of the four just compared
    if given is None:
        for r in stack.resources:  # what --cluster or a load file says, where no code does
            if r.type == "kubernetes_cluster" and r.deployment in (d.name, None):
                said = r.attributes.get("service")
                kind = str(said.value).replace("-", "_") if said is not None else ""
                if kind in ("eks", "aks", "gke", "self_managed"):
                    return kind  # type: ignore[return-value]  # one of the four just compared
    clusters = {
        r.address: _CLUSTERS[r.type]
        for r in stack.resources
        if r.type in _CLUSTERS and r.mode == "managed"
    }
    if given is not None:
        return clusters.get(given)
    kinds = set(clusters.values())
    return next(iter(kinds)) if len(kinds) == 1 else d.platform


# -- live and copies ---------------------------------------------------------------------------


def suggest_copies(
    stack: ParsedStack, settings: SystemSettings | None = None
) -> list[CopySuggestion]:
    """Return the live deployments whose folder says they are a test or staging copy.

    Nothing is changed: a person decides. Deployments somebody already gave a role are left
    out, and so is a system in which every deployment looks like one.
    """
    decided = settings.roles if settings is not None else {}
    words = {d.name: _copy_word(d.root) for d in stack.deployments}
    if all(words.values()):
        return []
    out = []
    for d in stack.deployments:
        word = words[d.name]
        if word is None or d.role == "copy" or d.name in decided:
            continue
        reason = f"Its folder {d.root} is called {word}"
        out.append(CopySuggestion(d.name, _counterpart(d, stack.deployments, words), reason))
    return out


def _counterpart(
    d: Deployment, all_of: Sequence[Deployment], words: Mapping[str, str | None]
) -> str | None:
    """Return the deployment beside ``d``: the same path but for the word that names it."""
    path = PurePosixPath(d.root)
    for other in all_of:
        beside = PurePosixPath(other.root)
        if words[other.name] is not None or other.framework != d.framework:
            continue
        if len(beside.parts) == len(path.parts) and path.parts:
            differ = [a != b for a, b in zip(path.parts, beside.parts, strict=True)]
            if sum(differ) == 1:
                return other.name
    return None


def copies(stack: ParsedStack) -> list[str]:
    """Return the names of the deployments that are copies."""
    return [d.name for d in stack.deployments if d.role == "copy"]


def aliases(stack: ParsedStack) -> dict[str, str]:
    """Return, for each address that is counted elsewhere, the address it is counted at."""
    return {other: o.address for o in stack.overlaps for other in o.others}


def short_names(stack: ParsedStack) -> dict[str, str]:
    """Return the full address for each one written without its deployment in front.

    A name that several live deployments have means the one in the first of them, so a load
    definition written for one deployment still fits when others are added beside it.
    """
    order = {d.name: i for i, d in enumerate(stack.deployments) if d.role != "copy"}
    full = {r.address for r in stack.resources}
    moved = aliases(stack)
    out: dict[str, str] = {}
    listed = [r for r in stack.resources if r.mode == "managed" and r.deployment in order]
    for resource in sorted(listed, key=lambda r: order[str(r.deployment)]):
        short = local_address(resource.address)
        if short not in full:
            out.setdefault(short, moved.get(resource.address, resource.address))
    return out


def live_stack(stack: ParsedStack) -> ParsedStack:
    """Return the live system: no copies, and what two deployments declare once.

    What pointed at a declaration that is not counted points at the one that is. The same
    object comes back when there is nothing to leave out.
    """
    gone = set(copies(stack))
    moved = aliases(stack)
    if not gone and not moved:
        return stack
    resources = [r for r in stack.resources if r.deployment not in gone and r.address not in moved]
    kept = {r.address for r in resources}

    def now(address: str) -> str:
        return moved.get(address, address)

    edges = [
        e
        if e.source not in moved and e.target not in moved
        else e.model_copy(update={"source": now(e.source), "target": now(e.target)})
        for e in stack.edges
    ]
    return stack.model_copy(
        update={
            "resources": resources,
            "edges": _sorted_edges(
                e for e in edges if e.source in kept and e.target in kept and e.source != e.target
            ),
            "unknowns": [u for u in stack.unknowns if u.address is None or u.address in kept],
            "warnings": [w for w in stack.warnings if w.deployment not in gone],
            "environments": [e for e in stack.environments if e.deployment not in gone],
            "deployments": [d for d in stack.deployments if d.name not in gone],
            "overlaps": [],
            "links": [
                k
                for link in stack.links
                if (k := link.model_copy(
                    update={"source": now(link.source), "target": now(link.target)}
                )).source in kept
                and k.target in kept
                and k.source != k.target
            ],
        }
    )  # fmt: skip


def copy_stack(stack: ParsedStack, name: str) -> ParsedStack:
    """Return one copy as a system of its own.

    Raises:
        KeyError: ``name`` is no deployment of the stack.
    """
    if name not in {d.name for d in stack.deployments}:
        raise KeyError(name)
    found = _only(stack, name)
    return found.model_copy(
        update={
            "deployments": [
                d.model_copy(update={"role": "live", "copy_of": None}) for d in found.deployments
            ]
        }
    )
