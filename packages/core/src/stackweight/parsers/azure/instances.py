"""Resource instances: what a declaration becomes once its loops are counted.

Everything about an instance is worked out when it is first read, so resources can refer to
each other in any order, as they do in Azure.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError
from stackweight.parsers.azure.engine import Memo, Trace
from stackweight.parsers.azure.evaluator import (
    MISSING,
    Deferred,
    Dynamic,
    Env,
    InstanceLike,
    failed,
    get_member,
)
from stackweight.parsers.azure.identity import Place, child_id, place_of, resource_id
from stackweight.parsers.azure.limits import MAX_COPIES
from stackweight.parsers.azure.nodes import (
    Array,
    CopyLoop,
    For,
    Literal,
    Node,
    Object,
    Spread,
    object_items,
)
from stackweight.parsers.azure.template import Declaration

if TYPE_CHECKING:
    from stackweight.parsers.azure.deployment import Deployment

__all__ = [
    "Expansion",
    "Instance",
    "InstanceList",
    "Runtime",
    "expand",
    "named_place",
    "nested_deployment",
]

_EXTENDS: Final = "/providers/"
"""What an older template writes in the type of a resource that extends another."""

_OWN: Final = frozenset({"name", "type", "apiversion", "id"})


@dataclass(slots=True)
class Expansion:
    """The instances of one declaration.

    ``unknown`` is what the number of instances depends on when it is not known; the one
    instance then stands for all of them.
    """

    instances: list[Instance] = field(default_factory=list)
    unknown: Blank | None = None


def expand(deployment: Deployment, declared: Declaration, parent: Instance | None) -> Expansion:
    """Repeat a declaration as its loop says. Raises nothing: an error is an unknown count."""
    env = deployment.env if parent is None else parent.env
    loop = declared.loop
    if loop is None:
        return Expansion([_instance(deployment, declared, env, None, parent)])
    evaluator = deployment.engine.evaluator
    try:
        rounds = _copies(deployment, loop, env)
        if len(rounds) > MAX_COPIES:
            raise EvalError(f"the loop makes {len(rounds)} resources, above {MAX_COPIES}")
    except (EvalError, _Unknown) as exc:
        blank = exc.blank if isinstance(exc, _Unknown) else failed(str(exc))
        index = Blank(f"{blank.key}#index", "", blank.reasons, blank.params)
        if isinstance(loop, CopyLoop):
            inner = env.with_copy(loop.name, index)
        else:
            item = evaluator.member(blank, "item")
            names = {loop.item: item} | ({loop.index: index} if loop.index else {})
            inner = env.with_names(names)
        return Expansion([_instance(deployment, declared, inner, "*", parent)], blank)
    return Expansion([_instance(deployment, declared, r, i, parent) for i, r in enumerate(rounds)])


class _Unknown(Exception):
    """The number of rounds depends on a value that is not known."""

    def __init__(self, blank: Blank) -> None:
        super().__init__()
        self.blank = blank


def _copies(deployment: Deployment, loop: For | CopyLoop, env: Env) -> list[Env]:
    evaluator = deployment.engine.evaluator
    if isinstance(loop, For):
        rounds = evaluator.rounds(loop, env)
        if isinstance(rounds, Blank):
            raise _Unknown(rounds)
        return rounds
    count = evaluator.eval(loop.count, env)
    if isinstance(count, Blank):
        raise _Unknown(count)
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise EvalError(f"the count of loop {loop.name} is not a number")
    if count > MAX_COPIES:
        raise EvalError(f"the loop makes {count} resources, above the limit of {MAX_COPIES}")
    return [env.with_copy(loop.name, i) for i in range(count)]


def _instance(
    deployment: Deployment,
    declared: Declaration,
    env: Env,
    index: int | str | None,
    parent: Instance | None,
) -> Instance:
    deployment.engine.count_instance()
    return Instance(deployment, declared, env, index, parent)


class Instance:
    """One resource, or one module, of a deployment.

    Attributes:
        env: The scope of its body, with the loop position and the names of its siblings.
        index: Its place in a loop, ``"*"`` when the loop's length is not known, or ``None``.
        parent: The instance it is declared inside.
        opened: The deployment a module stands for, once it is read.
        traces: The parameters behind each written value, by path.
    """

    __slots__ = (
        "_condition",
        "_id",
        "_name",
        "_own_name",
        "_props",
        "_type",
        "declared",
        "deployment",
        "env",
        "index",
        "opened",
        "parent",
        "traces",
    )

    def __init__(
        self,
        deployment: Deployment,
        declared: Declaration,
        env: Env,
        index: int | str | None,
        parent: Instance | None,
    ) -> None:
        """Create an instance without evaluating it."""
        self.deployment = deployment
        self.declared = declared
        self.index = index
        self.parent = parent
        self.traces: dict[str, Trace] = {}
        self._name, self._type, self._id = Memo(), Memo(), Memo()
        self._condition, self.opened, self._own_name = Memo(), Memo(), Memo()
        self._props: dict[str, Memo] = {}
        siblings = {c.symbol: _Later(self, c) for c in declared.children if c.symbol is not None}
        self.env = env.with_names(siblings) if siblings else env

    # What it is

    @property
    def condition(self) -> bool | Blank:
        """Whether it is deployed: its own condition and those of the resources around it."""
        value: bool | Blank = self.deployment.engine.once(
            self._condition, self._decide, "a condition"
        )
        return value

    def _decide(self) -> bool | Blank:
        outer = True if self.parent is None else self.parent.condition
        if outer is False or self.declared.condition is None:
            return outer
        value = self.deployment.engine.evaluator.attempt(self.declared.condition, self.env)
        if isinstance(value, Blank):
            return value
        if not isinstance(value, bool):
            return failed("the condition is not true or false")
        return outer if value else False

    @property
    def name(self) -> str:
        """The full name, with the names of its parents, blanks as tokens."""
        return self._told(self._name, self._full_name, "its name")

    @property
    def name_trace(self) -> Trace:
        """The parameters behind the name."""
        return self._name.trace if self.name else {}

    def _told(self, memo: Memo, compute: Callable[[], str], what: str) -> str:
        """Return a text that always has a value: one with an error becomes a blank."""
        engine = self.deployment.engine
        try:
            return str(engine.once(memo, compute, what))
        except EvalError as exc:
            return engine.blanks.token(failed(str(exc)))

    def own_name(self) -> str:
        """Return the name as the declaration writes it, without the parent's."""
        return self._told(self._own_name, self._written_name, "its name")

    def _written_name(self) -> str:
        evaluator = self.deployment.engine.evaluator
        if self.declared.name is None:
            return self.declared.symbol or "main"
        return evaluator.text(evaluator.attempt(self.declared.name, self.env))

    def _full_name(self) -> str:
        own, above = self.own_name(), self.above()
        return own if above is None else f"{above.name}/{own}"

    @property
    def short_name(self) -> str:
        """The last part of the name."""
        return self.name.rpartition("/")[2]

    @property
    def type(self) -> str:
        """The full resource type."""
        return self._told(self._type, self._full_type, "its type")

    def _full_type(self) -> str:
        own = self.declared.type.strip("/")
        if self.parent is not None and "." not in own.split("/")[0]:
            return f"{self.parent.type}/{own}"
        if _EXTENDS in own:  # Microsoft.Storage/storageAccounts/providers/locks
            space = self._extended(own)[1]
            return f"{space}/{own.partition(_EXTENDS)[2]}"
        return own

    def _extended(self, own: str) -> tuple[str, str, str]:
        """Split a name written for a type with ``/providers/`` in it.

        Returns:
            The name of the resource it extends, the namespace of its own type and its name:
            ``store/Microsoft.Authorization/lock`` holds all three.
        """
        depth = own.partition(_EXTENDS)[0].count("/")
        parts = self._full_name().split("/")
        space = parts[depth] if depth < len(parts) else "Microsoft.Unknown"
        return "/".join(parts[:depth]), space, "/".join(parts[depth + 1 :])

    def above(self) -> Instance | None:
        """Return the parent resource: the one around it, or the one ``parent`` names."""
        if self.parent is not None and self.declared.scope is None:
            own = self.declared.type
            return self.parent if "." not in own.split("/")[0] else None
        if self.declared.parent is None:
            return None
        value = self.deployment.engine.evaluator.attempt(self.declared.parent, self.env)
        return value.instance if isinstance(value, Runtime) else None

    @property
    def id(self) -> str:
        """The resource id, blanks as tokens."""
        return self._told(self._id, self._make_id, "its id")

    def _make_id(self) -> str:
        own = self.declared.type.strip("/")
        if _EXTENDS in own:
            extended, _, name = self._extended(own)
            base = resource_id(self.deployment.place.id, own.partition(_EXTENDS)[0], extended)
            return resource_id(base, self.type, name)
        above = self.above()
        if above is not None:
            kind = self.type.rpartition("/")[2]
            return child_id(above.id, kind, self.short_name)
        return resource_id(self.scope_id(), self.type, self.name)

    def place_text(self, name: str) -> str | None:
        """Return a property that says where a nested deployment goes, as text."""
        value = self.property(name)
        if value is MISSING or value is None:
            return None
        return self.deployment.engine.evaluator.text(value)

    def scope_id(self) -> str:
        """Return the id of the scope it is deployed to, or of the resource it extends."""
        evaluator = self.deployment.engine.evaluator
        if self.declared.module is not None and self.declared.module.wrapped:
            return named_place(self.deployment.place, self).id
        if self.declared.scope is None:
            return self.deployment.place.id
        value = evaluator.attempt(self.declared.scope, self.env)
        if isinstance(value, Runtime):
            return value.instance.id
        if isinstance(value, Mapping):
            value = get_member(value, "id")
        if isinstance(value, str) and "/" in value:
            if value.startswith("/") or value.startswith("\ue000"):
                return value.rstrip("/")
            namespace, *rest = value.split("/")  # Microsoft.Storage/storageAccounts/name
            type_, name = "/".join([namespace, *rest[::2]]), "/".join(rest[1::2])
            return resource_id(self.deployment.place.id, type_, name)
        return self.deployment.place.id

    def names(self) -> list[str]:
        """Return the texts that refer to it: its id, name and symbolic name."""
        out = [self.id.lower(), self.name.lower()]
        if self.declared.module is not None and self.declared.symbol is not None:
            out.append(self.declared.symbol.lower())
        return out

    def with_children(self) -> list[Instance]:
        """Return the instance and everything declared inside it."""
        out = [self]
        for child in self.declared.children:
            for instance in self.deployment.expansion(child, self).instances:
                out.extend(instance.with_children())
        return out

    def child(self, name: str) -> Declaration | None:
        """Return the resource declared inside it under a symbolic name."""
        return next((c for c in self.declared.children if c.symbol == name), None)

    # Its body

    def property(self, name: str) -> Any:  # noqa: ANN401
        """Return a top-level property of the body, or :data:`MISSING`."""
        memo = self._props.get(name)
        if memo is None:
            memo = self._props[name] = Memo()
        engine = self.deployment.engine
        return engine.once(memo, lambda: self._property(name), f"property {name}")

    def _property(self, name: str) -> Any:  # noqa: ANN401
        items = object_items(self.declared.body)
        if items is None:
            body = self.deployment.engine.evaluator.eval(self.declared.body, self.env)
            if isinstance(body, Blank):
                return body
            return get_member(body, name) if isinstance(body, Mapping) else MISSING
        node = get_member(items, name)
        return MISSING if node is MISSING else self._walk(node, self.env, name)

    def _walk(self, node: Node, env: Env, path: str) -> Any:  # noqa: ANN401
        """Evaluate a property tree, noting the parameters behind each written value.

        A value that has an error becomes unknown on its own, so the rest of the resource
        is still read.
        """
        if isinstance(node, Literal):
            return node.value
        if isinstance(node, Object):
            items = object_items(node)
            if items is not None:
                return {k: self._walk(v, env, f"{path}.{k}") for k, v in items.items()}
        elif isinstance(node, Array) and not any(isinstance(i, Spread) for i in node.items):
            return [
                self._walk(item, env, f"{path}.{i}")
                for i, item in enumerate(node.items)
                if not isinstance(item, Spread)
            ]
        engine = self.deployment.engine
        value, trace = engine.traced(lambda: engine.evaluator.attempt(node, env))
        if trace:
            self.traces[path] = trace
            engine.read(trace)
        return value

    def body(self) -> dict[str, Any]:
        """Return every property that is written, evaluated."""
        items = object_items(self.declared.body)
        if items is None:
            value = self.deployment.engine.evaluator.attempt(self.declared.body, self.env)
            return dict(value) if isinstance(value, Mapping) else {}
        out: dict[str, Any] = {}
        for name in items:
            try:
                out[name] = self.property(name)
            except EvalError as exc:
                out[name] = failed(str(exc))
        return out


def named_place(current: Place, instance: Instance) -> Place:
    """Return the scope the properties of an ARM deployment name."""
    subscription = instance.place_text("subscriptionId")
    group, scope = instance.place_text("resourceGroup"), instance.place_text("scope")
    if scope is not None:
        if scope in ("/", "tenant"):
            return Place()
        named = scope if scope.startswith("/") else f"/providers/{scope}"
        return place_of(named, current) or current
    if group is not None:
        return current.in_group(group, subscription)
    return current if subscription is None else current.at_subscription(subscription)


class _Later(Deferred):
    """A nested resource's symbolic name, looked up when it is read."""

    def __init__(self, parent: Instance, declared: Declaration) -> None:
        self.parent = parent
        self.declared = declared

    def resolve(self) -> Any:  # noqa: ANN401
        return self.parent.deployment.handle(self.declared, self.parent)


class InstanceList(InstanceLike):
    """The value of a symbolic name with a loop."""

    def __init__(self, expansion: Expansion) -> None:
        """Wrap the instances of a declaration."""
        self.expansion = expansion
        self.key = f"list:{id(expansion)}"

    def at(self, key: Any) -> Any:  # noqa: ANN401
        """Return one instance. An unknown number gives the first one."""
        instances = self.expansion.instances
        if self.expansion.unknown is not None:
            return Runtime(instances[0])
        if isinstance(key, Blank):
            return Runtime(instances[0]) if instances else MISSING
        if isinstance(key, int) and 0 <= key < len(instances):
            return Runtime(instances[key])
        return MISSING

    def member(self, name: str) -> Any:  # noqa: ANN401
        """Return an instance by its number."""
        return self.at(int(name)) if name.isdigit() else MISSING

    def plain(self) -> Any:  # noqa: ANN401
        """Return the instances as a list, or the unknown length."""
        if self.expansion.unknown is not None:
            return self.expansion.unknown
        return [Runtime(i) for i in self.expansion.instances]


class Runtime(Dynamic):
    """A deployed resource, or a part of one.

    What the template declares is read from the declaration. Everything else exists only
    after deployment and becomes a blank that refers to the resource.
    """

    def __init__(self, instance: Instance, path: tuple[str, ...] = (), value: Any = None) -> None:  # noqa: ANN401
        """Refer to ``instance``, or to its declared ``value`` at ``path``."""
        self.instance = instance
        self.path = path
        self.value = value
        self.key = f"{instance.id}|{'.'.join(path)}"

    def member(self, name: str) -> Any:  # noqa: ANN401
        """Return a property: as declared, or known after deployment."""
        folded = name.lower()
        if not self.path:
            found = self._top(name, folded)
        elif isinstance(self.value, Mapping):
            found = get_member(self.value, name)
        elif isinstance(self.value, list) and name.isdigit():
            found = self.value[int(name)] if int(name) < len(self.value) else MISSING
        else:
            found = MISSING
        path = (*self.path, name)
        if found is MISSING or found is None:
            if folded == "id" and self.path:
                part = self._part_id()
                if part is not None:
                    return part
            return self._after(path)
        if isinstance(found, Mapping | list):
            return Runtime(self.instance, path, found)
        return found

    def _top(self, name: str, folded: str) -> Any:  # noqa: ANN401
        instance = self.instance
        if instance.declared.module is not None and folded == "outputs":
            return Outputs(instance, wrapped=instance.declared.module.wrapped)
        if folded in _OWN:
            blanks = instance.deployment.engine.blanks
            match folded:
                case "id":
                    return instance.id
                case "name":
                    return blanks.value(instance.own_name())
                case "type":
                    return instance.type
                case _:
                    return instance.declared.version
        return instance.property(name)

    def _part_id(self) -> str | None:
        """Return the id of a part with a name of its own, such as a subnet of a network."""
        name = get_member(self.value, "name") if isinstance(self.value, Mapping) else MISSING
        if len(self.path) < 2 or not self.path[-1].isdigit() or name is MISSING:
            return None
        text = self.instance.deployment.engine.evaluator.text(name)
        parts = [p for p in self.path[1:-1] if p.lower() != "properties"]
        return child_id(self.instance.id, parts[-1], text) if len(parts) == 1 else None

    def _after(self, path: tuple[str, ...]) -> Blank:
        text = ".".join(path)
        name = self.instance.deployment.engine.blanks.show(self.instance.name)
        return Blank(
            f"ref({self.instance.id}).{text}",
            f"{name}.{path[-1]}",
            refs=frozenset({(self.instance.id, text)}),
        )

    def nested(self, name: str) -> Any:  # noqa: ANN401
        """Return a resource declared inside this one."""
        declared = self.instance.child(name)
        if declared is None:
            raise EvalError(f"no resource {name} is declared here")
        return self.instance.deployment.handle(declared, self.instance)

    def invoke(self, name: str, _args: list[Any]) -> Any:  # noqa: ANN401
        """Return the unknown result of a call such as ``listKeys`` or ``getSecret``."""
        return self._after((name,))

    def plain(self) -> Any:  # noqa: ANN401
        """Return what the template declares, parts of the resource as resources again."""
        if not self.path:
            instance = self.instance
            return {**instance.body(), "id": instance.id, "name": self.member("name")}
        if isinstance(self.value, list):
            return [
                Runtime(self.instance, (*self.path, str(i)), v)
                if isinstance(v, Mapping | list)
                else v
                for i, v in enumerate(self.value)
            ]
        return self.value


class Outputs(Dynamic):
    """The outputs of a module; ARM wraps each one as ``{value: ...}``."""

    def __init__(self, instance: Instance, *, wrapped: bool) -> None:
        """Read outputs of the deployment ``instance`` stands for."""
        self.instance = instance
        self.wrapped = wrapped
        self.key = f"{instance.id}|outputs"

    def member(self, name: str) -> Any:  # noqa: ANN401
        """Return one output."""
        value = nested_output(self.instance, name)
        return {"value": value} if self.wrapped else value

    def plain(self) -> Any:  # noqa: ANN401
        """Return every output."""
        nested = nested_deployment(self.instance)
        if isinstance(nested, Blank):
            return nested
        return {n: self.member(n) for n in nested.template.outputs}


def nested_deployment(instance: Instance) -> Deployment | Blank:
    """Return the deployment a module instance stands for, or why it cannot be read."""
    engine = instance.deployment.engine
    try:
        value: Deployment | Blank = engine.once(
            instance.opened,
            lambda: instance.deployment.open(instance),
            f"module {engine.blanks.show(instance.name)}",
        )
    except EvalError as exc:
        return failed(str(exc))
    return value


def nested_output(instance: Instance, name: str) -> Any:  # noqa: ANN401
    """Return an output of the deployment a module instance stands for."""
    nested = nested_deployment(instance)
    if isinstance(nested, Blank):
        return instance.deployment.engine.evaluator.member(nested, f"outputs.{name}")
    return nested.output(name)
