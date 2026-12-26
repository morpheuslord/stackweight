"""Turn the statements of a Bicep file into a :class:`~..template.DeploymentTemplate`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from stackweight.parsers.azure.bicep.parser import Statement, TypeInfo, parse_bicep
from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.files import join_path
from stackweight.parsers.azure.nodes import (
    Failure,
    Literal,
    Node,
    Object,
    Property,
    Spread,
)
from stackweight.parsers.azure.template import (
    DEPLOYMENT_TYPE,
    Declaration,
    DeploymentTemplate,
    FunctionDef,
    ImportedName,
    ModuleSource,
    Output,
    Parameter,
)

__all__ = ["add_shared", "read_bicep", "type_text"]

type Warn = Callable[[str, str, str, int | None], None]
"""Records a problem: a code, a message, the file and the line."""

_META: Final = frozenset({"name", "parent", "scope", "dependson", "params"})
"""Properties of a body that say how it is deployed, not what the resource is."""


def read_bicep(text: str, file: str, warn: Warn) -> DeploymentTemplate:
    """Read one Bicep file. What cannot be read is reported and left out."""

    def syntax(message: str, line: int) -> None:
        warn("bicep_syntax", f"could not read part of the file: {message}", file, line)

    out = DeploymentTemplate(file, "bicep")
    types: dict[str, TypeInfo] = {}
    secure_types: set[str] = set()
    statements = parse_bicep(text, syntax)
    for item in statements:
        if item.kind == "type" and item.type is not None:
            types[item.name] = item.type
            if _has(item, "secure"):
                secure_types.add(item.name)
    for item in statements:
        match item.kind:
            case "targetScope":
                if isinstance(item.value, Literal):
                    out.scope = str(item.value.value)
            case "param":
                out.parameters[item.name] = _parameter(item, types, secure_types)
            case "output":
                out.outputs[item.name] = Output(item.value or Literal(None))
            case "resource":
                out.resources.append(_resource(item))
            case "module":
                out.resources.append(_module(item))
            case _:
                add_shared(item, out, file, warn)
    return out


def add_shared(item: Statement, out: DeploymentTemplate, file: str, warn: Warn) -> None:
    """Add a statement that Bicep and parameter files share: a variable, function or import."""
    match item.kind:
        case "var":
            out.variables[item.name] = item.value or Literal(None)
        case "func":
            out.functions[item.name] = FunctionDef(item.params, item.value or Literal(None))
        case "import" if item.text:
            if ":" in item.text:
                message = f"{item.text} comes from a registry; what it exports is not known"
                warn("azure_import_not_in_stack", message, file, item.line)
                missing = Failure(f"{item.text} is not in the stack")
                out.variables.update(dict.fromkeys(item.names, missing))
                return
            try:
                path = join_path(file, item.text)
            except EvalError as exc:
                warn("azure_module_not_read", str(exc), file, item.line)
                return
            if item.name:
                out.namespaces[item.name] = path
            for name, original in item.names.items():
                out.imports[name] = ImportedName(path, original)


def _has(item: Statement, name: str) -> bool:
    return any(d.name == name for d in item.decorators)


def type_text(info: TypeInfo | None, types: dict[str, TypeInfo]) -> tuple[str, bool]:
    """Return the base type behind a type expression, and whether it takes null."""
    nullable = False
    if info is None:
        return "any", True
    for _ in range(16):
        nullable = nullable or info.nullable
        if info.name not in types:
            break
        info = types[info.name]
    return info.name, nullable


def _parameter(item: Statement, types: dict[str, TypeInfo], secure: set[str]) -> Parameter:
    name, nullable = type_text(item.type, types)
    allowed = next((d.args[0] for d in item.decorators if d.name == "allowed" and d.args), None)
    return Parameter(
        name=item.name,
        type=name,
        default=item.value,
        nullable=nullable,
        secure=_has(item, "secure") or (item.type is not None and item.type.name in secure),
        allowed=allowed,
        line=item.line,
    )


def _resource(item: Statement) -> Declaration:
    found = item.resource
    body = found.body if found is not None else Literal({})
    out = Declaration(
        type=item.text.partition("@")[0].rpartition(":")[2],
        name=_part(body, "name"),
        body=_without_meta(body),
        line=item.line,
        version=item.text.partition("@")[2],
        symbol=item.name,
        condition=found.condition if found else None,
        loop=found.loop if found else None,
        existing=item.existing,
        parent=_part(body, "parent"),
        scope=_part(body, "scope"),
    )
    if out.type.lower() == DEPLOYMENT_TYPE.lower() and not out.existing:
        inner = _part(body, "properties") or Literal({})
        out.module = ModuleSource(
            "link",
            link=_part(inner, "templateLink"),
            value=_part(inner, "template"),
            params=_part(inner, "parameters"),
            wrapped=True,
        )
    for child in found.children if found else ():
        declared = _resource(child)
        declared.container = out
        out.children.append(declared)
    return out


def _module(item: Statement) -> Declaration:
    out = _resource(item)
    out.type = DEPLOYMENT_TYPE
    body = item.resource.body if item.resource is not None else Literal({})
    remote = ":" in item.text
    out.module = ModuleSource(
        kind="remote" if remote else "file", path=item.text, params=_part(body, "params")
    )
    return out


def _part(body: Node, name: str) -> Node | None:
    """Return one property of a body."""
    if isinstance(body, Literal):
        values = body.value
        return Literal(values[name]) if isinstance(values, dict) and name in values else None
    if isinstance(body, Object):
        for item in body.items:
            if isinstance(item, Property) and item.key == name:
                return item.value
    return None


def _without_meta(body: Node) -> Node:
    if isinstance(body, Literal) and isinstance(body.value, dict):
        return Literal({k: v for k, v in body.value.items() if k.lower() not in _META})
    if isinstance(body, Object):
        kept = [
            i
            for i in body.items
            if isinstance(i, Spread) or not isinstance(i.key, str) or i.key.lower() not in _META
        ]
        return Object(tuple(kept))
    return body
