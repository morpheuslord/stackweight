"""One deployment: its parameters, variables, outputs and the names its expressions use."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.hiding.values import hide_named
from stackweight.parsers.azure.blanks import Blank, EvalError
from stackweight.parsers.azure.context import CONTEXT, FILE_FUNCTIONS, list_function
from stackweight.parsers.azure.convert import as_type
from stackweight.parsers.azure.engine import NO_VALUE, Engine, Memo, RootValue
from stackweight.parsers.azure.evaluator import MISSING, Env, Scope, UserFunction, failed
from stackweight.parsers.azure.identity import GROUP_TYPE, Place
from stackweight.parsers.azure.instances import (
    Expansion,
    Instance,
    InstanceList,
    Runtime,
    expand,
)
from stackweight.parsers.azure.limits import MAX_VALUE_DEPTH
from stackweight.parsers.azure.modules import (
    find_module,
    module_label,
    module_place,
    module_values,
)
from stackweight.parsers.azure.template import Declaration, DeploymentTemplate

__all__ = ["Deployment", "FileScope"]

_SYMBOL: Final = re.compile(r"^([A-Za-z_][\w-]*)(?:\[(\d+)\])?$")

type Given = Callable[[], Any]
"""Works out the value a parent deployment passes for a parameter."""


class FileScope(Scope):
    """The values a file exports, read through ``import``."""

    def __init__(self, engine: Engine, template: DeploymentTemplate) -> None:
        """Look names up in ``template``."""
        self.engine = engine
        self.template = template
        self._memo: dict[tuple[str, str], Memo] = {}
        self._spaces: dict[str, FileScope] = {}

    def memo(self, kind: str, name: str) -> Memo:
        """Return the slot that keeps a value once it is worked out."""
        return self._memo.setdefault((kind, name), Memo())

    def file_scope(self, path: str) -> FileScope:
        """Return the exports of another file."""
        if path not in self._spaces:
            try:
                template = self.engine.load(path)
            except EvalError as exc:
                message = f"what it imports is not known: {exc}"
                self.engine.files.warn(
                    "azure_module_not_read", message, self.template.file, None, path
                )
                raise
            self._spaces[path] = FileScope(self.engine, template)
        return self._spaces[path]

    def symbol(self, name: str, env: Env) -> Any:  # noqa: ANN401
        """Return what an identifier names."""
        if name in self.template.variables:
            return self.variable(name)
        found = self.template.imports.get(name)
        if found is not None:
            return self.file_scope(found.file).symbol(found.name, env)
        if name in self.template.namespaces:
            scope = self.file_scope(self.template.namespaces[name])
            return {v: scope.variable(v) for v in scope.template.variables}
        raise EvalError(f"the name {name} is not defined")

    def parameter(self, name: str) -> Any:  # noqa: ANN401
        """Refuse: a file that only exports values has no parameters."""
        raise EvalError(f"parameter {name} is not available here")

    def variable(self, name: str) -> Any:  # noqa: ANN401
        """Return a variable."""
        key, node = _find(self.template.variables, name)
        if node is None:
            raise EvalError(f"variable {name} is not defined")
        engine, env = self.engine, Env(self)
        return engine.once(
            self.memo("var", key),
            lambda: hide_named(engine.evaluator.eval(node, env), key),
            f"variable {name}",
        )

    def function(self, name: str) -> UserFunction | None:
        """Return a function the file defines or imports."""
        if not self.template.functions and not self.template.imports:
            return None  # most templates define none, and every call asks
        found = self.template.functions.get(name)
        if found is None and self.template.language == "arm":
            _, found = _find(self.template.functions, name)
        if found is not None:
            return UserFunction(found.params, found.body, self)
        imported = self.template.imports.get(name)
        return self.file_scope(imported.file).function(imported.name) if imported else None

    def namespace(self, name: str) -> Scope | None:
        """Return the scope behind ``import * as name``."""
        path = self.template.namespaces.get(name)
        return None if path is None else self.file_scope(path)

    def context(self, name: str, args: list[Any], _env: Env) -> Any:  # noqa: ANN401
        """Call a function that does not need a deployment."""
        folded = name.lower()
        return CONTEXT[folded](self, name, args) if folded in FILE_FUNCTIONS else NotImplemented


class Deployment(FileScope):
    """A template with its parameters, deployed to a scope.

    Attributes:
        place: Where its resources go.
        path: The modules around it, ending with its own name; empty for the root.
        env: The scope its expressions are read in: its own, or for an ARM template with
            outer evaluation the one around it.
        conditional: Whether a condition nobody can decide may leave it out.
    """

    def __init__(
        self,
        engine: Engine,
        template: DeploymentTemplate,
        place: Place,
        *,
        given: Mapping[str, Given] | None = None,
        root_values: Mapping[str, RootValue] | None = None,
        parent: Deployment | None = None,
        name: str = "main",
        path: tuple[str, ...] = (),
        env: Env | None = None,
        conditional: bool = False,
    ) -> None:
        """Create a deployment. Nothing is evaluated until it is read."""
        super().__init__(engine, template)
        self.place = place
        self.parent = parent
        self.name = name
        self.path = path
        self.env = env if env is not None else Env(self)
        self.conditional = conditional
        self._given = {k.lower(): v for k, v in (given or {}).items()}
        self._root = None if root_values is None else {k.lower(): v for k, v in root_values.items()}
        self._symbols = {d.symbol: d for d in template.resources if d.symbol is not None}
        self._expansions: dict[tuple[int, int], Expansion] = {}
        self._index: dict[str, Instance] | None = None

    # Names

    def symbol(self, name: str, env: Env) -> Any:  # noqa: ANN401
        """Return what a Bicep identifier names."""
        if name in self.template.parameters:
            return self.parameter(name)
        found = self._symbols.get(name)
        if found is not None:
            return self.handle(found)
        return super().symbol(name, env)

    def parameter(self, name: str) -> Any:  # noqa: ANN401
        """Return a parameter's value."""
        key, _ = _find(self.template.parameters, name)
        return self.engine.once(
            self.memo("param", key), lambda: self._parameter(key, name), f"parameter {name}"
        )

    def _parameter(self, key: str, name: str) -> Any:  # noqa: ANN401
        declared = self.template.parameters.get(key)
        if declared is None:
            raise EvalError(f"parameter {name} is not declared")
        engine = self.engine
        value: Any = MISSING
        default = False
        if self._root is not None and key.lower() in self._root:
            value = self._root[key.lower()].value
        elif key.lower() in self._given:
            value = self._given[key.lower()]()
        if (value is MISSING or value is None) and declared.default is not None:
            value, default = engine.evaluator.eval(declared.default, self.env), True
        elif value is MISSING and declared.nullable:
            value, default = None, True
        if self._root is not None:
            engine.trace[key] = default
        if declared.secure and value != "":
            return _masked(value, _secret(self.path, key))
        if value is MISSING:
            return self._no_value(key)
        value = hide_named(as_type(value, declared.type, key), key)
        if declared.allowed is not None and isinstance(value, str | int):
            self._check_allowed(key, value)
        return value

    def _no_value(self, name: str) -> Blank:
        if self._root is None:
            return failed(f"module {'.'.join(self.path)} gets no value for parameter {name}")
        return Blank(f"param:{name.lower()}", name, frozenset({NO_VALUE + name}), frozenset({name}))

    def _check_allowed(self, name: str, value: str | int) -> None:
        declared = self.template.parameters[name]
        if declared.allowed is None:
            return
        allowed = self.engine.evaluator.attempt(declared.allowed, self.env)
        if not isinstance(allowed, list) or any(isinstance(a, Blank) for a in allowed):
            return
        folded = [a.lower() if isinstance(a, str) else a for a in allowed]
        if (value.lower() if isinstance(value, str) else value) not in folded:
            raise EvalError(f"parameter {name} does not allow the value {value}")

    def output(self, name: str) -> Any:  # noqa: ANN401
        """Return an output.

        Raises:
            EvalError: When the template has no such output or its value has an error.
        """
        key, declared = _find(self.template.outputs, name)
        if declared is None:
            raise EvalError(f"{self.name} has no output {name}")
        evaluator = self.engine.evaluator
        return self.engine.once(
            self.memo("output", key),
            lambda: evaluator.eval(declared.value, self.env),
            f"output {name}",
        )

    # Resources

    def expansion(self, declared: Declaration, parent: Instance | None = None) -> Expansion:
        """Return the instances of a declaration, worked out once per surrounding instance."""
        key = (id(declared), id(parent))
        found = self._expansions.get(key)
        if found is None:
            found = self._expansions[key] = expand(self, declared, parent)
        return found

    def handle(self, declared: Declaration, parent: Instance | None = None) -> Any:  # noqa: ANN401
        """Return the value a symbolic name stands for: a resource, or a list of them."""
        expansion = self.expansion(declared, parent)
        if declared.loop is not None:
            return InstanceList(expansion)
        return Runtime(expansion.instances[0]) if expansion.instances else None

    def index(self) -> Mapping[str, Instance]:
        """Return this template's resources by id, name and symbolic name, in lower case."""
        if self._index is None:
            self._index = {}  # names that refer back here find nothing instead of looping
            found: dict[str, Instance] = {}
            for instance in self.all_instances():
                for key in instance.names():
                    found.setdefault(key, instance)
            self._index = found
        return self._index

    def all_instances(self) -> list[Instance]:
        """Return every instance this template declares, nested ones after their parent."""
        out: list[Instance] = []
        for declared in self.template.resources:
            for instance in self.expansion(declared).instances:
                out.extend(instance.with_children())
        return out

    def find(self, text: str) -> Instance | None:
        """Return the resource an id, name or symbolic name refers to, here or further out."""
        match = _SYMBOL.match(text)
        if match is not None and match[1] in self._symbols:
            instances = self.expansion(self._symbols[match[1]]).instances
            position = int(match[2] or 0)
            return instances[position] if position < len(instances) else None
        scope: Deployment | None = self
        while scope is not None:
            found = scope.index().get(text.lower())
            if found is not None:
                return found
            scope = scope.parent
        return None

    def declared_group(self, place: Place) -> Instance | None:
        """Return the resource group of a scope when this or an outer template creates it."""
        wanted = place.id.lower()
        scope: Deployment | None = self
        while scope is not None:
            for declared in scope.template.resources:
                if declared.type.lower() == GROUP_TYPE and not declared.existing:
                    for instance in scope.expansion(declared).instances:
                        if instance.id.lower() == wanted:
                            return instance
            scope = scope.parent
        return None

    def open(self, instance: Instance) -> Deployment | Blank:
        """Return the deployment of a module declared here, or why it cannot be read.

        Raises:
            EvalError: When its template cannot be read.
        """
        found = find_module(self, instance)
        if isinstance(found, Blank):
            return found
        self.engine.count_deployment()
        return Deployment(
            self.engine,
            found.template,
            module_place(self, instance, found.template),
            given=module_values(self, instance),
            parent=self,
            name=instance.name,
            path=(*self.path, module_label(self, instance)),
            env=instance.env if found.outer else None,
            conditional=self.conditional or isinstance(instance.condition, Blank),
        )

    def context(self, name: str, args: list[Any], _env: Env) -> Any:  # noqa: ANN401
        """Call a function that depends on this deployment."""
        folded = name.lower()
        call = CONTEXT.get(folded)
        if call is None and folded.startswith("list") and len(folded) > 4:
            call = list_function
        return NotImplemented if call is None else call(self, name, args)


def _secret(path: tuple[str, ...], name: str) -> Blank:
    """A secret parameter. Its value is never read into the result."""
    return Blank(
        f"secret:{'.'.join(path)}:{name}", name, frozenset({f"parameter {name} is a secret"})
    )


def _masked(value: Any, secret: Blank, depth: int = 0) -> Any:  # noqa: ANN401
    """Hide the texts of a secret value; how many there are may decide what is created."""
    if isinstance(value, Mapping) and depth < MAX_VALUE_DEPTH:
        return {k: _masked(v, secret, depth + 1) for k, v in value.items()}
    if isinstance(value, list) and depth < MAX_VALUE_DEPTH:
        return [_masked(v, secret, depth + 1) for v in value]
    return value if isinstance(value, Blank | bool) else secret


def _find[T](table: Mapping[str, T], name: str) -> tuple[str, T | None]:
    """Look a name up as Azure does, without case, and return its declared spelling."""
    if name in table:
        return name, table[name]
    folded = name.lower()
    for key, value in table.items():
        if key.lower() == folded:
            return key, value
    return name, None
