"""Find the template, scope and parameter values of a nested deployment or Bicep module."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import unquote

from stackweight.hiding.values import HIDDEN
from stackweight.parsers.azure.arm.template import read_template
from stackweight.parsers.azure.blanks import Blank, EvalError, has_token
from stackweight.parsers.azure.evaluator import MISSING, Dynamic, get_member
from stackweight.parsers.azure.files import join_path
from stackweight.parsers.azure.identity import Place, place_of
from stackweight.parsers.azure.instances import named_place
from stackweight.parsers.azure.limits import MAX_MODULE_DEPTH
from stackweight.parsers.azure.nodes import Node, object_items
from stackweight.parsers.azure.template import DeploymentTemplate

if TYPE_CHECKING:
    from stackweight.parsers.azure.deployment import Deployment
    from stackweight.parsers.azure.instances import Instance

__all__ = [
    "STACK_SCHEME",
    "Found",
    "find_module",
    "local_file",
    "module_label",
    "module_place",
    "module_values",
]

STACK_SCHEME: Final = "stack://files/"
"""Base address of the files in the stack, what ``deployment()`` reports as its link."""

_UNFIT: Final = re.compile(r"[{}\[\]\s\"']+")


@dataclass(frozen=True, slots=True)
class Found:
    """The template of a module, and whether its expressions use the names around it."""

    template: DeploymentTemplate
    outer: bool = False


def find_module(deployment: Deployment, instance: Instance) -> Found | Blank:
    """Return the template of a module, or a blank with the reason it cannot be read.

    Raises:
        EvalError: When it names a file that is not in the stack.
    """
    source = instance.declared.module
    if source is None:
        raise EvalError(f"{instance.name} is not a module")
    engine = deployment.engine
    if len(deployment.path) >= MAX_MODULE_DEPTH:
        raise EvalError("modules are nested too deeply")
    if source.kind == "inline" and source.template is not None:
        return Found(source.template, source.outer)
    if source.kind == "file":
        return Found(_load(deployment, join_path(deployment.template.file, source.path)))
    if source.kind == "remote":
        engine.files.warn(
            "azure_module_not_in_stack",
            f"module {source.path} comes from a registry and is not in the stack, so its "
            "resources are not in the estimate; upload the JSON that bicep build writes "
            "next to the file to include them",
            deployment.template.file,
            instance.declared.line,
            f"module {source.path}",
        )
        return _missing(f"module {source.path} is not in the stack")
    if source.value is not None:
        data = engine.evaluator.attempt(source.value, instance.env)
        if isinstance(data, Mapping):
            return Found(read_template(data, deployment.template.file))
    link = engine.evaluator.attempt(source.link, instance.env) if source.link else None
    return _linked(deployment, instance, link)


def _missing(reason: str) -> Blank:
    return Blank(f"module:{reason}", "module", frozenset({reason}))


def _load(deployment: Deployment, path: str) -> DeploymentTemplate:
    scope: Deployment | None = deployment
    while scope is not None:
        if scope.template.file == path:
            raise EvalError(f"module {path} uses itself")
        scope = scope.parent
    return deployment.engine.load(path)


def _linked(deployment: Deployment, instance: Instance, link: Any) -> Found | Blank:  # noqa: ANN401
    """Read a linked template from the stack, by relative path or by the end of its address."""
    engine = deployment.engine
    if not isinstance(link, Mapping):
        return link if isinstance(link, Blank) else _missing("the linked template has no address")
    relative, uri = get_member(link, "relativePath"), get_member(link, "uri")
    if isinstance(relative, str) and not has_token(relative):
        path = join_path(deployment.template.file, relative)
        if engine.files.exists(path):
            return Found(_load(deployment, path))
        address = relative
    else:
        if uri is MISSING:
            uri = get_member(link, "id")
        address = "" if uri is MISSING else engine.evaluator.text(uri)
        local = local_file(deployment, address)
        if local is not None:
            return Found(_load(deployment, local))
    shown = engine.blanks.show(address).split("?")[0].removeprefix(STACK_SCHEME)
    engine.files.warn(
        "azure_linked_template",
        f"linked template {shown or 'without an address'} is not in the stack, so its "
        "resources are not in the estimate",
        deployment.template.file,
        instance.declared.line,
        f"linked template {shown}".rstrip(),
    )
    return _missing(f"linked template {shown} is not in the stack")


def local_file(deployment: Deployment, address: str) -> str | None:
    """Return the stack's copy of a linked file.

    Templates usually link to where they are published. The same file is in the stack at the
    end of that address, below the template that links to it or a folder above it.
    """
    files, blanks = deployment.engine.files, deployment.engine.blanks
    # A token for the address comes last; written as text, it is hidden with its question mark.
    text = address.split("?")[0].removesuffix(HIDDEN)
    pieces = [p for p in blanks.pieces(text) if isinstance(p, str)]
    known = next((p for p in reversed(pieces) if p.endswith((".json", ".bicep"))), None)
    if known is None:
        return None
    if known.startswith(STACK_SCHEME):
        exact = unquote(known.removeprefix(STACK_SCHEME))
        if files.exists(exact):
            return exact
    parts = [p for p in unquote(known).split("/") if p not in ("", ".", "..")]
    folder = PurePosixPath(deployment.template.file).parent
    folders = [folder, *folder.parents]
    for start in range(len(parts)):
        for base in folders:
            candidate = "/".join([*(p for p in base.parts if p != "."), *parts[start:]])
            if candidate != deployment.template.file and files.exists(candidate):
                return candidate
    return None


def module_place(deployment: Deployment, instance: Instance, template: DeploymentTemplate) -> Place:
    """Return the scope a module is deployed to."""
    current = deployment.place
    source = instance.declared.module
    if source is None or not source.wrapped:
        if instance.declared.scope is not None:
            return place_of(instance.scope_id(), current) or current
        return current
    place = named_place(current, instance)
    return place.at_subscription() if template.scope == "subscription" else place


def module_label(deployment: Deployment, instance: Instance) -> str:
    """Return the name of a module inside addresses.

    A nested template has the name of its deployment. In a loop that name usually holds the
    index already, so the index is added only when the copies share one name.
    """
    shown = instance.declared.symbol
    if shown is None:
        shown = deployment.engine.blanks.show(instance.name)
        shown = _UNFIT.sub("", shown).replace(".", "-") or "nested"
        copies = deployment.expansion(instance.declared, instance.parent).instances[:2]
        if isinstance(instance.index, int) and len({c.name for c in copies}) == len(copies):
            return shown
    return shown if instance.index is None else f"{shown}[{instance.index}]"


def module_values(deployment: Deployment, instance: Instance) -> dict[str, Callable[[], Any]]:
    """Return the parameters a module is given, each worked out when it is read."""
    source = instance.declared.module
    if source is None or source.params is None:
        return {}
    evaluator, env, wrapped = deployment.engine.evaluator, instance.env, source.wrapped
    items = object_items(source.params)
    if items is None:
        whole = evaluator.attempt(source.params, env)
        if isinstance(whole, Dynamic):
            whole = whole.plain()
        if not isinstance(whole, Mapping):
            return {}
        return {str(k): _constant(_unwrap(v) if wrapped else v) for k, v in whole.items()}

    def read(node: Node) -> Callable[[], Any]:
        if not wrapped:
            return lambda: evaluator.eval(node, env)
        inner = object_items(node)
        if inner is None:
            return lambda: _unwrap(evaluator.eval(node, env))
        value: Node | None = next((v for k, v in inner.items() if k.lower() == "value"), None)
        if value is None:  # a reference to a key vault secret
            return _constant(_vault_secret())
        found = value
        return lambda: evaluator.eval(found, env)

    return {name: read(node) for name, node in items.items()}


def _constant(value: Any) -> Callable[[], Any]:  # noqa: ANN401
    return lambda: value


def _unwrap(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, Dynamic):
        return value.member("value")
    if isinstance(value, Mapping):
        found = get_member(value, "value")
        return _vault_secret() if found is MISSING else found
    return value


def _vault_secret() -> Blank:
    return Blank("secret:keyvault", "secret", frozenset({"the value is a key vault secret"}))
