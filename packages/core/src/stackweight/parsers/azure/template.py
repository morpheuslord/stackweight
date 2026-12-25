"""What one template file declares, whichever language it is written in."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal as Choice

from stackweight.parsers.azure.nodes import CopyLoop, For, Node

__all__ = [
    "Declaration",
    "DeploymentTemplate",
    "FunctionDef",
    "ImportedName",
    "ModuleSource",
    "Output",
    "Parameter",
]

DEPLOYMENT_TYPE = "Microsoft.Resources/deployments"
"""The resource type of a nested deployment; a Bicep module becomes one."""


@dataclass(slots=True)
class Parameter:
    """One parameter a template takes."""

    name: str
    type: str = "string"
    default: Node | None = None
    nullable: bool = False
    secure: bool = False
    allowed: Node | None = None
    line: int | None = None


@dataclass(slots=True)
class Output:
    """One value a template returns."""

    value: Node
    condition: Node | None = None


@dataclass(slots=True)
class FunctionDef:
    """A function a template defines."""

    params: tuple[str, ...]
    body: Node


@dataclass(slots=True)
class ImportedName:
    """A variable or function taken from another file (``import {a as b} from 'x.bicep'``)."""

    file: str
    name: str


@dataclass(slots=True)
class ModuleSource:
    """Where the template of a nested deployment or module comes from.

    Attributes:
        kind: ``inline`` for a template written in place, ``file`` for a path next to this
            template, ``link`` for an ARM ``templateLink`` whose address is an expression,
            ``remote`` for a registry or template spec module.
        template: The inline template.
        path: The path of a ``file``, or the address of a ``remote`` module.
        link: The ``templateLink`` object of an ARM deployment.
        value: An expression that gives the template, such as a file loaded as JSON.
        params: The parameter values, an object.
        wrapped: Whether each parameter is written ``{value: ...}``, as ARM does.
        outer: Whether expressions inside an inline template use the names of the template
            around it, ARM's default.
    """

    kind: Choice["inline", "file", "link", "remote"]
    template: DeploymentTemplate | None = None
    path: str = ""
    link: Node | None = None
    value: Node | None = None
    params: Node | None = None
    wrapped: bool = False
    outer: bool = False


@dataclass(slots=True)
class Declaration:
    """One resource or module declaration.

    Attributes:
        symbol: The symbolic name, when the language or version has one.
        type: The resource type; relative to the parent's for a nested resource.
        name: The name expression.
        body: The whole body.
        line: The line it starts on.
        version: The API version, which only expressions read.
        condition: The deploy condition.
        loop: What repeats it. The loop's own body is not used.
        existing: Whether it only refers to a resource made elsewhere.
        parent: The expression naming its parent resource (Bicep's ``parent``).
        scope: The expression naming where it is deployed, or what it extends.
        module: Set for a nested deployment or module.
        children: Resources declared inside it.
        container: The resource it is declared inside.
    """

    type: str
    name: Node | None
    body: Node
    line: int
    version: str = ""
    symbol: str | None = None
    condition: Node | None = None
    loop: For | CopyLoop | None = None
    existing: bool = False
    parent: Node | None = None
    scope: Node | None = None
    module: ModuleSource | None = None
    children: list[Declaration] = field(default_factory=list)
    container: Declaration | None = None


@dataclass(slots=True)
class DeploymentTemplate:
    """One parsed template or Bicep file."""

    file: str
    language: Choice["arm", "bicep"]
    scope: str = "resourceGroup"
    parameters: dict[str, Parameter] = field(default_factory=dict)
    variables: dict[str, Node] = field(default_factory=dict)
    functions: dict[str, FunctionDef] = field(default_factory=dict)
    resources: list[Declaration] = field(default_factory=list)
    outputs: dict[str, Output] = field(default_factory=dict)
    imports: dict[str, ImportedName] = field(default_factory=dict)
    namespaces: dict[str, str] = field(default_factory=dict)
