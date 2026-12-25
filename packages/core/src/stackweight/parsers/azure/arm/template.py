"""Turn the JSON of an ARM template into a :class:`~..template.DeploymentTemplate`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.parsers.azure.arm.expression import parse_text
from stackweight.parsers.azure.arm.reader import line_of
from stackweight.parsers.azure.evaluator import MISSING, get_member
from stackweight.parsers.azure.nodes import (
    Array,
    Call,
    CopyLoop,
    Failure,
    Literal,
    Node,
    Object,
    Property,
)
from stackweight.parsers.azure.template import (
    DEPLOYMENT_TYPE,
    Declaration,
    DeploymentTemplate,
    FunctionDef,
    ModuleSource,
    Output,
    Parameter,
)

__all__ = ["SCHEMAS", "read_template", "template_scope", "to_node"]

SCHEMAS: Final = {
    "deploymenttemplate.json": "resourceGroup",
    "subscriptiondeploymenttemplate.json": "subscription",
    "managementgroupdeploymenttemplate.json": "managementGroup",
    "tenantdeploymenttemplate.json": "tenant",
}
"""The file each scope's ``$schema`` names."""

_NOT_BODY: Final = frozenset(
    {"type", "apiversion", "name", "condition", "copy", "dependson", "resources", "comments"}
    | {"scope", "existing", "metadata", "import", "extension"}
)
_SECURE: Final = frozenset({"securestring", "secureobject"})


def template_scope(data: object) -> str | None:
    """Return the scope a template's ``$schema`` deploys to, or ``None`` for other JSON."""
    schema = data.get("$schema") if isinstance(data, Mapping) else None
    if not isinstance(schema, str):
        return None
    return SCHEMAS.get(schema.rstrip("#").rpartition("/")[2].lower())


def read_template(
    data: Mapping[str, Any], file: str, scope: str | None = None
) -> DeploymentTemplate:
    """Read a whole template, also one nested inside another."""
    out = DeploymentTemplate(file, "arm", template_scope(data) or scope or "resourceGroup")
    definitions = _object(data, "definitions")
    for name, value in _object(data, "parameters").items():
        out.parameters[name] = _parameter(name, value, definitions)
    _variables(_object(data, "variables"), out)
    for group in _list(data, "functions"):
        if isinstance(group, Mapping):
            space = get_member(group, "namespace")
            for name, value in _object(group, "members").items():
                out.functions[f"{space}.{name}"] = _function(value)
    resources = get_member(data, "resources")
    if isinstance(resources, Mapping):  # languageVersion 2.0 names every resource
        for symbol, value in resources.items():
            _add(out.resources, value, file, symbol)
    elif isinstance(resources, list):
        for value in resources:
            _add(out.resources, value, file, None)
    for name, value in _object(data, "outputs").items():
        out.outputs[name] = _output(name, value)
    return out


def _object(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    found = get_member(data, name)
    return found if isinstance(found, Mapping) else {}


def _list(data: Mapping[str, Any], name: str) -> list[Any]:
    found = get_member(data, name)
    return found if isinstance(found, list) else []


def _optional(data: Mapping[str, Any], name: str) -> Node | None:
    found = get_member(data, name)
    return None if found is MISSING else to_node(found)


# Declarations


def _parameter(name: str, value: Any, definitions: Mapping[str, Any]) -> Parameter:  # noqa: ANN401
    if not isinstance(value, Mapping):
        return Parameter(name)
    seen = 0
    merged = dict(value)
    while isinstance(merged.get("$ref"), str) and seen < 16:
        target = definitions.get(merged.pop("$ref").rpartition("/")[2])
        merged = {**target, **merged} if isinstance(target, Mapping) else merged
        seen += 1
    type_ = str(get_member(merged, "type")).lower()
    return Parameter(
        name=name,
        type={"securestring": "string", "secureobject": "object"}.get(type_, type_),
        default=_optional(value, "defaultValue"),
        nullable=get_member(merged, "nullable") is True,
        secure=type_ in _SECURE,
        allowed=_optional(merged, "allowedValues"),
        line=line_of(value),
    )


def _variables(values: Mapping[str, Any], out: DeploymentTemplate) -> None:
    for name, value in values.items():
        if name.lower() == "copy" and isinstance(value, list):
            for loop in value:
                if isinstance(loop, Mapping) and isinstance(loop.get("name"), str):
                    out.variables[loop["name"]] = _copy(loop, loop["name"])
        else:
            out.variables[name] = to_node(value)


def _function(value: Any) -> FunctionDef:  # noqa: ANN401
    if not isinstance(value, Mapping):
        return FunctionDef((), Failure("the function is not an object"))
    params = [str(p.get("name")) for p in _list(value, "parameters") if isinstance(p, Mapping)]
    result = get_member(_object(value, "output"), "value")
    body = Failure("the function has no output") if result is MISSING else to_node(result)
    return FunctionDef(tuple(params), body)


def _output(name: str, value: Any) -> Output:  # noqa: ANN401
    if not isinstance(value, Mapping):
        return Output(Failure(f"output {name} is not an object"))
    copy = get_member(value, "copy")
    if isinstance(copy, Mapping):
        return Output(_copy(copy, name), _optional(value, "condition"))
    found = _optional(value, "value")
    return Output(found or Literal(None), _optional(value, "condition"))


def _add(into: list[Declaration], value: Any, file: str, symbol: str | None) -> None:  # noqa: ANN401
    if not isinstance(value, Mapping) or not isinstance(get_member(value, "type"), str):
        return
    into.append(_resource(value, file, symbol))


def _resource(value: Mapping[str, Any], file: str, symbol: str | None) -> Declaration:
    copy = get_member(value, "copy")
    loop = None
    if isinstance(copy, Mapping):
        loop = CopyLoop(str(get_member(copy, "name")), _count(copy), Literal(None))
    type_ = str(get_member(value, "type")).strip()
    body = {k: v for k, v in value.items() if k.lower() not in _NOT_BODY}
    scope = _optional(value, "scope")
    out = Declaration(
        type=type_,
        name=_optional(value, "name"),
        body=to_node(body),
        line=line_of(value),
        version=str(get_member(value, "apiVersion")),
        symbol=symbol,
        condition=_optional(value, "condition"),
        loop=loop,
        existing=get_member(value, "existing") is True,
        scope=scope,
    )
    if type_.lower() == DEPLOYMENT_TYPE.lower():
        if scope is not None:  # read with the other properties that say where it goes
            out.body = to_node({**body, "scope": get_member(value, "scope")})
        out.module = _deployment(value, file)
    elif out.existing:
        out.scope = scope or _existing_scope(value)
    for child in _list(value, "resources"):
        _add(out.children, child, file, None)
    for declared in out.children:
        declared.container = out
    return out


def _existing_scope(value: Mapping[str, Any]) -> Node | None:
    """An existing resource names another scope with the properties of a deployment."""
    group, subscription = (get_member(value, n) for n in ("resourceGroup", "subscriptionId"))
    if group is MISSING:
        return None
    args = [to_node(v) for v in (subscription, group) if v is not MISSING]
    return Call("resourceGroup", tuple(args))


def _deployment(value: Mapping[str, Any], file: str) -> ModuleSource:
    properties = _object(value, "properties")
    params = _optional(properties, "parameters")
    template = get_member(properties, "template")
    if isinstance(template, Mapping):
        options = _object(properties, "expressionEvaluationOptions")
        inner = str(get_member(options, "scope")).lower() == "inner"
        nested = read_template(template, file)
        if not inner:  # only the resources are read; names come from the template around it
            nested.parameters = {}
        return ModuleSource("inline", template=nested, params=params, wrapped=True, outer=not inner)
    link = _optional(properties, "templateLink")
    given = None if template is MISSING else to_node(template)
    return ModuleSource("link", link=link, value=given, params=params, wrapped=True)


# Values


def _count(copy: Mapping[str, Any]) -> Node:
    return _optional(copy, "count") or Failure("a copy loop has no count")


def _copy(copy: Mapping[str, Any], name: str) -> CopyLoop:
    return CopyLoop(name, _count(copy), _optional(copy, "input") or Literal(None))


def to_node(value: Any) -> Node:  # noqa: ANN401
    """Return the node for a JSON value. One without expressions becomes a literal."""
    if isinstance(value, str):
        return parse_text(value)
    if isinstance(value, Mapping):
        return _object_node(value)
    if isinstance(value, list):
        items = [to_node(v) for v in value]
        if all(isinstance(i, Literal) for i in items):
            return Literal([i.value for i in items if isinstance(i, Literal)])
        return Array(tuple(items))
    return Literal(value)


def _object_node(value: Mapping[str, Any]) -> Node:
    items: list[Property] = []
    for key, inner in value.items():
        if key.lower() == "copy" and isinstance(inner, list) and _is_copy(inner):
            items.extend(Property(str(c["name"]), _copy(c, str(c["name"]))) for c in inner)
            continue
        name = parse_text(key)
        text = str(name.value) if isinstance(name, Literal) else name
        items.append(Property(text, to_node(inner)))
    if all(isinstance(i.key, str) and isinstance(i.value, Literal) for i in items):
        return Literal({str(i.key): i.value.value for i in items if isinstance(i.value, Literal)})
    return Object(tuple(items))


def _is_copy(value: list[Any]) -> bool:
    return bool(value) and all(
        isinstance(c, Mapping) and isinstance(c.get("name"), str) and "count" in c for c in value
    )
