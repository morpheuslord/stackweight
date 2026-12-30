"""Reading a whole system from the working folder: the base and every other deployment at once.

Each deployment is found by itself, whatever it is written in, and keeps the name it had in the
version recorded last. One that cannot be read does not stop the others: it is listed with the
file and the line, and nothing is recorded until it reads again or its last good version is kept.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Final

from pydantic import ValidationError

from stackweight.cli.parse_cmd import parse_other
from stackweight.environments.reading import check_found
from stackweight.errors import StackweightError
from stackweight.history.matching import local_address
from stackweight.history.system import (
    BASE,
    SystemSettings,
    arrange,
    deployment_stack,
    joined_stack,
    unprefixed,
)
from stackweight.ingest.inventory import StackInventory, detect_stack
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.models.parsed_stack import Deployment, Framework, ParsedStack, StackWarning
from stackweight.models.values import Origin, Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.repo.errors import BadProject, RepoError
from stackweight.repo.project import DeploymentEntry, Project, Repository, slug

__all__ = ["Failure", "Flags", "Reading", "Switch", "read_system", "renamed", "settings_for"]

_BROKEN: Final = frozenset(
    {"hcl_syntax", "bicep_syntax", "json_syntax", "unreadable_file", "azure_template_not_read"}
    | {"template_unreadable", "cdk_manifest_unreadable", "cdk_not_synthesised"}
    | {"kubernetes_document", "ansible_yaml_error", "ansible_file_unreadable"}
)
"""Warnings that mean a part of the code was not read, so what was read is not the system."""
_PREFIXES: Final = re.compile(
    r"^(?:could not (?:read part of|parse) (?:the )?file: |a Kubernetes document was not read: "
    r"|(?:the template in )?\S+ was not read: |\S+\.ya?ml: )"
)
_PLACE: Final = re.compile(r",? (?:at|on) line (\d+)(?:, column \d+)?$")
_CODE: Final = (".tf", ".tf.json", ".yaml", ".yml", ".json", ".bicep", ".template")
_ALIKE: Final = 0.5
"""Share of resource types two deployments have in common when one replaced the other."""
_SAME: Final = 0.6
"""Share of resources two deployments have in common when they are one, in two folders."""
_COPY: Final = 0.8
"""Share of resources with the same settings when one deployment is a second copy of another."""


@dataclass(frozen=True, slots=True)
class Failure:
    """A deployment that could not be read.

    Attributes:
        name: The deployment; ``None`` for a file that several may use.
        file: The file, relative to the project.
        line: The line in it, when known.
        message: What is wrong, in a few words.
    """

    name: str | None
    file: str
    line: int | None
    message: str

    @property
    def where(self) -> str:
        """The file and line as people write them."""
        return f"{self.file}, line {self.line}" if self.line else self.file


@dataclass(frozen=True, slots=True)
class Switch:
    """A deployment that is written in another framework than in the version before."""

    name: str
    before: Framework
    after: Framework


@dataclass(frozen=True, slots=True)
class Flags:
    """What the command line says about one reading.

    Attributes:
        options: Values, workspace and clusters for the parsers.
        paths: Only these folders and files, relative to the project; all of it when empty.
        keep: Deployments to take from the version before, as they were there.
    """

    options: ParseOptions = field(default_factory=ParseOptions)
    paths: Sequence[str] = ()
    keep: Sequence[str] = ()


@dataclass(slots=True)
class Reading:
    """The system as the working folder has it now.

    Attributes:
        stack: Everything that could be read, put together; ``None`` when there is nothing.
        failures: What could not be read.
        switches: Deployments written in another framework than before.
        gone: Deployments of the version before that are no longer there.
        warnings: The parsers' other warnings.
    """

    stack: ParsedStack | None
    failures: list[Failure] = field(default_factory=list)
    switches: list[Switch] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)

    @property
    def failed(self) -> list[str]:
        """The names of the deployments that could not be read, each once."""
        return list(dict.fromkeys(f.name for f in self.failures if f.name is not None))


def settings_for(project: Project, owners: Mapping[str, str]) -> SystemSettings:
    """Return what the project's files say about its deployments, as the assembler takes it."""
    entries = project.deployments
    names: dict[str, str] = {}
    for entry in entries:
        if entry.framework is not None:
            names[f"{entry.framework}:{entry.root}"] = entry.name
        names.setdefault(entry.root, entry.name)
    return SystemSettings(
        roles={e.name: e.role for e in entries if e.role is not None},
        copy_of={e.name: e.copy_of for e in entries if e.copy_of is not None},
        order=_order(entries),
        owners=dict(owners),
        clusters={e.name: on for e in entries if (on := e.cluster or _service(e)) is not None},
        names=names,
    )


def _order(entries: Sequence[DeploymentEntry]) -> list[str]:
    """Return the order of the deployments. The base stays first while it is not listed."""
    names = [e.name for e in entries]
    return names if not names or BASE in names else [BASE, *names]


def _service(entry: DeploymentEntry) -> str | None:
    """Return the service a deployment was said to run on, such as ``gke``."""
    if entry.runs_on is None:
        return None
    given = dict(part.partition("=")[::2] for part in entry.runs_on.split(","))
    found = given.get("service", "").strip().lower().replace("-", "_")
    return found if found in ("eks", "aks", "gke", "self_managed") else None


def _choice(entry: DeploymentEntry) -> ClusterChoice:
    given: dict[str, object] = {}
    for part in (entry.runs_on or "").split(","):
        key, mark, value = part.partition("=")
        if mark:
            given[key.strip()] = value.strip()
    try:
        return ClusterChoice.model_validate(given, strict=False)
    except ValidationError as exc:
        why = exc.errors(include_url=False)[0]["msg"].removeprefix("Value error, ")
        msg = f"what {entry.name} runs on isn't valid ({entry.runs_on}): {why}"
        raise BadProject(msg) from None


def _under(root: str, folder: str) -> bool:
    return folder in ("", ".") or root == folder or root.startswith(f"{folder}/")


def _choice_of(project: Project, paths: Sequence[str]) -> Callable[[str], bool]:
    """Return what says whether a file or folder is asked for and not ignored."""

    def takes(text: str) -> bool:
        # A folder that is ignored takes everything below it along.
        within = [text, *(p.as_posix() for p in PurePosixPath(text).parents if p.name)]
        for pattern in project.ignore:
            if _under(text, pattern.rstrip("/")) or any(fnmatch(f, pattern) for f in within):
                return False
        return not paths or any(_under(text, p) for p in paths)

    return takes


def _wanted(inventory: StackInventory, takes: Callable[[str], bool]) -> StackInventory:
    """Leave out the roots that are ignored or not asked for."""
    roots = {f: [r for r in found if takes(r.as_posix())] for f, found in inventory.roots.items()}
    roots = {f: found for f, found in roots.items() if found}
    kinds = list(roots)
    kind = "empty" if not kinds else kinds[0] if len(kinds) == 1 else "mixed"
    return inventory.model_copy(update={"roots": roots, "kind": kind})


# -- names -------------------------------------------------------------------------------------


def renamed(stack: ParsedStack, names: Mapping[str, str]) -> ParsedStack:
    """Return a system with deployments under other names. Addresses stay as they are."""

    def now(name: str | None) -> str | None:
        return names.get(name, name) if name is not None else None

    return stack.model_copy(
        update={
            "deployments": [
                d.model_copy(update={"name": now(d.name), "copy_of": now(d.copy_of)})
                for d in stack.deployments
            ],
            "resources": [
                r.model_copy(update={"deployment": now(r.deployment)})
                if r.deployment in names
                else r
                for r in stack.resources
            ],
            "outputs": [
                o.model_copy(update={"deployment": now(o.deployment)}) for o in stack.outputs
            ],
            "states": [
                s.model_copy(update={"deployment": now(s.deployment)}) for s in stack.states
            ],
            "warnings": [
                w.model_copy(update={"deployment": now(w.deployment)}) for w in stack.warnings
            ],
        }
    )


def _kinds(stack: ParsedStack, name: str) -> set[str]:
    several = len(stack.deployments) > 1
    return {
        r.type
        for r in stack.resources
        if r.mode == "managed" and (not several or r.deployment == name)
    }


def _own(stack: ParsedStack, name: str) -> set[str]:
    several = len(stack.deployments) > 1
    return {
        local_address(r.address)
        for r in stack.resources
        if r.mode == "managed" and (not several or r.deployment == name)
    }


def _settings(stack: ParsedStack, name: str) -> dict[str, tuple[str, object]]:
    """Return what one deployment sets on each resource, under the address in its own code."""
    alone = unprefixed(
        deployment_stack(stack, name), next(d for d in stack.deployments if d.name == name)
    )
    return {
        local_address(r.address): (r.type, {k: v.value for k, v in r.attributes.items()})
        for r in alone.resources
        if r.mode == "managed"
    }


def _copies(stack: ParsedStack, one: str, other: str) -> bool:
    """Whether most resources of two deployments are the same, down to their settings."""
    a, b = _settings(stack, one), _settings(stack, other)
    same = sum(b.get(address) == settings for address, settings in a.items())
    return bool(a) and same / len(a.keys() | b.keys()) >= _COPY


def _counted_twice(stack: ParsedStack, before: ParsedStack, elsewhere: Sequence[str]) -> list[str]:
    """Return the deployments kept elsewhere that one in this folder was a second copy of.

    Before 1.1.0 an archive and a clone of the same code became two deployments. The one in this
    folder stays. Two environments made from the same code have settings of their own, so both
    stay.
    """
    now = {(d.name, d.framework) for d in stack.deployments}
    here = [
        d for d in before.deployments if (d.name, d.framework) in now and d.name not in elsewhere
    ]
    return [
        old.name
        for old in before.deployments
        if old.name in elsewhere
        and any(d.framework == old.framework and _copies(before, old.name, d.name) for d in here)
    ]


def _found_here(
    stack: ParsedStack, before: ParsedStack, elsewhere: Sequence[str]
) -> dict[str, str]:
    """Return the earlier name of each deployment of this folder that was read from another one.

    An archive that was uploaded has its code in a folder of its own, and so has a clone that
    somebody started the project from. Most resources are the same then. Counting it as one more
    deployment would add everything up twice. One that was recorded under a name of its own is a
    deployment of its own.
    """
    known = {d.name for d in before.deployments}
    scored: list[tuple[float, str, str]] = []
    for old in before.deployments:
        if old.name not in elsewhere:
            continue
        had = _own(before, old.name)
        for new in stack.deployments:
            if new.framework != old.framework or new.name in known:
                continue
            has = _own(stack, new.name)
            alike = len(had & has) / len(had | has) if had | has else 0.0
            if alike >= _SAME:
                scored.append((alike, old.name, new.name))
    out: dict[str, str] = {}
    for _, old_name, new_name in sorted(scored, reverse=True):
        if new_name not in out and old_name not in out.values():
            out[new_name] = old_name
    return out


def _near(a: str, b: str) -> bool:
    """Whether two roots are in the same folder or one inside the other."""
    one = PurePosixPath(a).parent if PurePosixPath(a).suffix else PurePosixPath(a)
    two = PurePosixPath(b).parent if PurePosixPath(b).suffix else PurePosixPath(b)
    return one == two or one in two.parents or two in one.parents


def _replaced(stack: ParsedStack, before: ParsedStack) -> dict[str, str]:
    """Return the old name for each new deployment that took the place of one that is gone.

    That is one in another framework, in or beside the old folder, or with mostly the same kinds
    of resources.
    """
    now = {d.name: d for d in stack.deployments}
    then = {d.name: d for d in before.deployments}
    missing = [d for name, d in then.items() if name not in now]
    fresh = [d for name, d in now.items() if name not in then]
    scored: list[tuple[float, str, str]] = []
    for old in missing:
        had = _kinds(before, old.name)
        for new in fresh:
            if new.framework == old.framework:
                continue
            has = _kinds(stack, new.name)
            alike = len(had & has) / len(had | has) if had | has else 0.0
            if alike >= _ALIKE or (_near(old.root, new.root) and alike > 0):
                scored.append((alike, old.name, new.name))
    out: dict[str, str] = {}
    for _, old_name, new_name in sorted(scored, reverse=True):
        if new_name not in out and old_name not in out.values():
            out[new_name] = old_name
    return out


# -- what could not be read --------------------------------------------------------------------


def _plain(warning: StackWarning) -> tuple[str, int | None]:
    """Return a parser's message without what the line around it says already."""
    text = _PREFIXES.sub("", warning.message)
    place = _PLACE.search(text)
    line = int(place[1]) if place else warning.origin.line if warning.origin else None
    return _PLACE.sub("", text), line


def _failures(warnings: Iterable[StackWarning], roots: Mapping[str, str]) -> list[Failure]:
    found: dict[str, Failure] = {}
    for warning in warnings:
        if warning.code not in _BROKEN:
            continue
        file = warning.origin.file if warning.origin is not None else ""
        message, line = _plain(warning)
        owners = [(len(root), name) for name, root in roots.items() if _under(file, root)]
        name = max(owners)[1] if owners else None
        old = found.get(file)
        if old is None or (old.line is None and line is not None):
            found[file] = Failure(name, file or "a file", line, message)
    return sorted(found.values(), key=lambda f: (f.name or "", f.file))


def _still_has_code(path: Path) -> bool:
    if path.is_file():
        return True
    return path.is_dir() and any(p.name.endswith(_CODE) for p in path.iterdir() if p.is_file())


def _lost(
    repo: Repository,
    stack: ParsedStack | None,
    before: ParsedStack | None,
    paths: Sequence[str],
    elsewhere: Sequence[str],
) -> list[Failure]:
    """Return the deployments whose folder has code in it that no longer reads as anything."""
    now = {d.name for d in stack.deployments} if stack is not None else set()
    out = []
    for d in before.deployments if before is not None else ():
        if d.name in now or d.name in elsewhere or not repo.is_inside(d.root):
            continue
        if paths and not any(_under(d.root, p) for p in paths):
            continue
        if _still_has_code(repo.root / d.root):
            words = f"nothing in it reads as {_LABELS[d.framework]} any more"
            out.append(Failure(d.name, d.root, None, words))
    return out


_LABELS: Final[Mapping[Framework, str]] = {
    "terraform": "Terraform",
    "ansible": "Ansible",
    "cloudformation": "CloudFormation",
    "cdk": "CDK",
    "arm": "Azure ARM",
    "bicep": "Bicep",
    "kubernetes": "Kubernetes",
}


# -- reading -----------------------------------------------------------------------------------


def _said_before(before: ParsedStack | None) -> dict[str, ClusterChoice]:
    """Return what the version before says each set of Kubernetes objects runs on, by folder.

    One person answered that, and it is recorded with the scan. On another machine, without
    that person's project file, it still holds.
    """
    out: dict[str, ClusterChoice] = {}
    roots = {d.name: d.root for d in before.deployments} if before is not None else {}
    for resource in before.resources if before is not None else ():
        root = roots.get(resource.deployment or "")
        if resource.type != "kubernetes_cluster" or root is None:
            continue
        said = {
            name: value.value
            for name, value in resource.attributes.items()
            if value.source is Source.OVERRIDE and name in ClusterChoice.model_fields
        }
        try:
            choice = ClusterChoice.model_validate(said)
        except ValidationError:
            continue  # written by a version that knew other settings
        if said:
            out[root] = choice
    return out


def _clusters(project: Project, given: ParseOptions, before: ParsedStack | None) -> ParseOptions:
    if "" in given.clusters:  # said for all of them
        return given
    known = {e.root: _choice(e) for e in project.deployments if e.runs_on}
    named = {e.root for e in project.deployments if e.cluster}
    said = {root: c for root, c in _said_before(before).items() if root not in named}
    return given.model_copy(update={"clusters": {**said, **known, **given.clusters}})


def _environments(project: Project, given: ParseOptions) -> ParseOptions:
    """Add the environment each deployment is read for, by its folder."""
    known = {e.root: e.environment for e in project.deployments if e.environment}
    return given.model_copy(update={"environments": {**known, **given.environments}})


def _services(
    project: Project, options: ParseOptions, before: ParsedStack | None
) -> dict[str, str]:
    """Return the service each deployment was said to run on, by name, however it was said."""
    roots = {d.name: d.root for d in before.deployments} if before is not None else {}
    roots |= {e.name: e.root for e in project.deployments}
    out = {}
    for name, root in roots.items():
        choice = options.clusters.get(root) or options.clusters.get("")
        if choice is not None and choice.service is not None:
            out[name] = choice.service.replace("-", "_")
    return out


def _outside(
    repo: Repository, entry: DeploymentEntry, options: ParseOptions
) -> tuple[list[tuple[Deployment, ParsedStack]], list[Failure]]:
    """Read a deployment that is kept in another folder or archive."""
    path = (repo.root / entry.root).resolve()
    if not path.exists():
        why = f"there is no {entry.root}"
        return [], [Failure(entry.name, entry.root, None, why)]
    cluster = options.clusters.get(entry.root)
    own = options.model_copy(
        update={
            "clusters": {"": cluster} if cluster is not None else {},
            "environment": options.environments.get(entry.root) or options.environment,
            "environments": {},
        }
    )
    try:
        stack = parse_other(path, own)
    except (StackweightError, NotADirectoryError) as exc:
        return [], [Failure(entry.name, entry.root, None, str(exc))]
    parts = []
    roots = {}
    for d in stack.deployments:
        name = entry.name if d.name == BASE or len(stack.deployments) == 1 else d.name
        root = entry.root if d.root in ("", ".") else f"{entry.root}/{d.root}"
        placed = d.model_copy(update={"name": name, "root": root})
        parts.append((placed, deployment_stack(stack, d.name)))
        roots[name] = d.root if d.root != "." else ""
    failures = [
        Failure(f.name, f"{entry.root}/{f.file}", f.line, f.message)
        for f in _failures(stack.warnings, roots)
    ]
    return parts, failures


def _inside(
    repo: Repository,
    project: Project,
    flags: Flags,
    options: ParseOptions,
    settings: SystemSettings,
) -> ParsedStack | None:
    takes = _choice_of(project, flags.paths)
    inventory = _wanted(detect_stack(repo.root), takes)
    if inventory.kind == "empty":
        return None
    here = {r: n for r, n in options.environments.items() if repo.is_inside(r)}
    stack = parse_stack(
        repo.root,
        options.model_copy(update={"environments": here}),
        allow_external_var_files=True,
        inventory=inventory,
        settings=settings,
        wanted=takes,
    )
    check_found(stack)
    return stack


def _parts(stack: ParsedStack | None) -> list[tuple[Deployment, ParsedStack]]:
    if stack is None:
        return []
    return [(d, deployment_stack(stack, d.name)) for d in stack.deployments]


def _names_before(
    settings: SystemSettings, before: ParsedStack | None, elsewhere: Sequence[str]
) -> SystemSettings:
    """Add the names of the version before to those the project file gives."""
    if before is None:
        return settings
    names = {
        f"{d.framework}:{d.root}": d.name for d in before.deployments if d.name not in elsewhere
    }
    given = set(settings.names.values())
    kept = {key: name for key, name in names.items() if name not in given}
    order = [*settings.order, *(d.name for d in before.deployments if d.name not in settings.order)]
    return settings.model_copy(update={"names": {**kept, **settings.names}, "order": order})


def read_system(
    repo: Repository,
    project: Project,
    flags: Flags,
    *,
    before: ParsedStack | None = None,
    before_name: str = "",
) -> Reading:
    """Read every deployment of the project and put them together.

    Args:
        repo: The project's folder.
        project: Its settings. A deployment that turns out to be in this folder is taken off
            the list of those kept elsewhere.
        flags: What the command line adds.
        before: The system as it was recorded last, for the names and for what is kept.
        before_name: What people call that version (``#21``), written on what is kept from it.

    Raises:
        RepoError: ``--keep`` names a deployment the version before does not have, or a setting
            is not valid.
    """
    owners = repo.owners()
    settings = _names_before(settings_for(project, owners), before, project.elsewhere)
    options = _environments(project, _clusters(project, flags.options, before))
    settings = settings.model_copy(
        update={"clusters": settings.clusters | _services(project, options, before)}
    )
    try:
        stack = _inside(repo, project, flags, options, settings)
    except StackweightError as exc:
        raise RepoError(str(exc)) from None
    roots = {d.name: d.root for d in stack.deployments} if stack is not None else {}
    failures = _failures(stack.warnings, roots) if stack is not None else []
    here: dict[str, str] = {}
    if stack is not None and project.elsewhere:
        stack = _own_names(repo, stack, project.elsewhere)
        if before is not None:
            twice = _counted_twice(stack, before, project.elsewhere)
            project.elsewhere = [n for n in project.elsewhere if n not in twice]
            here = _found_here(stack, before, project.elsewhere)
        if here:
            stack = renamed(stack, here)
            project.elsewhere = [n for n in project.elsewhere if n not in here.values()]
        roots = {d.name: d.root for d in stack.deployments}
        failures = _failures(stack.warnings, roots)
    parts = _parts(stack)
    apart = bool(here)
    for entry in project.deployments:
        if not repo.is_inside(entry.root):
            found, wrong = _outside(repo, entry, options)
            parts += found
            failures += wrong
            apart = True
    if project.elsewhere and before is not None:
        parts = [
            *((d, deployment_stack(before, d.name)) for d in before.deployments
              if d.name in project.elsewhere),
            *parts,
        ]  # fmt: skip
        apart = True
    if apart and parts:
        stack = arrange(joined_stack(parts, datetime.now(UTC)), settings)
    if stack is not None and before is not None:
        names = _replaced(stack, before)
        if names:
            stack = arrange(renamed(stack, names), settings)
            failures = [
                Failure(names.get(f.name, f.name) if f.name else None, f.file, f.line, f.message)
                for f in failures
            ]
    known = {f.name for f in failures}
    lost = _lost(repo, stack, before, flags.paths, project.elsewhere)
    failures += [f for f in lost if f.name not in known]
    if flags.keep:
        stack = _with_kept(stack, before, flags.keep, before_name, settings)
        failures = [f for f in failures if f.name not in flags.keep]
    return Reading(
        stack=stack,
        failures=failures,
        switches=_switches(stack, before),
        gone=_gone(stack, before, {f.name for f in failures}),
    )


def _own_names(repo: Repository, stack: ParsedStack, elsewhere: Sequence[str]) -> ParsedStack:
    """Name what is in this folder after it, when its name belongs to a part kept elsewhere."""
    taken = {d.name for d in stack.deployments} | set(elsewhere)
    names: dict[str, str] = {}
    for d in stack.deployments:
        if d.name not in elsewhere:
            continue
        wanted = slug(repo.root.name if d.root == "." else PurePosixPath(d.root).stem)
        free = (
            n for i in range(1, 1000) if (n := wanted if i == 1 else f"{wanted}-{i}") not in taken
        )
        names[d.name] = next(free)
        taken.add(names[d.name])
    return renamed(stack, names) if names else stack


def _switches(stack: ParsedStack | None, before: ParsedStack | None) -> list[Switch]:
    if stack is None or before is None:
        return []
    then = {d.name: d.framework for d in before.deployments}
    return [
        Switch(d.name, then[d.name], d.framework)
        for d in stack.deployments
        if d.name in then and then[d.name] != d.framework
    ]


def _gone(
    stack: ParsedStack | None, before: ParsedStack | None, failed: set[str | None]
) -> list[str]:
    if before is None:
        return []
    now = {d.name for d in stack.deployments} if stack is not None else set()
    return [d.name for d in before.deployments if d.name not in now and d.name not in failed]


def _with_kept(
    stack: ParsedStack | None,
    before: ParsedStack | None,
    keep: Sequence[str],
    before_name: str,
    settings: SystemSettings,
) -> ParsedStack:
    """Return the system with some deployments as the version before has them."""
    then = {d.name: d for d in before.deployments} if before is not None else {}
    for name in keep:
        if name not in then:
            known = ", ".join(then) or "none yet"
            msg = f"--keep {name}: the last scan has no deployment with that name (it has: {known})"
            raise RepoError(msg)
    parts = [(d, s) for d, s in _parts(stack) if d.name not in keep]
    for name in keep:
        old = then[name]
        kept = old.model_copy(update={"kept_from": old.kept_from or before_name})
        if before is not None:
            parts.append((kept, deployment_stack(before, name)))
    joined = joined_stack(parts, datetime.now(UTC))
    if stack is not None:
        broken = {_key(w.origin) for w in stack.warnings if w.code in _BROKEN}
        joined = joined.model_copy(
            update={"warnings": [w for w in joined.warnings if _key(w.origin) not in broken]}
        )
    return arrange(joined, settings)


def _key(origin: Origin | None) -> tuple[str, int | None] | None:
    return (origin.file, origin.line) if origin is not None else None
