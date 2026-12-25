"""Read ``.bicepparam`` files."""

from __future__ import annotations

from typing import Any

from stackweight.parsers.azure.bicep.parser import parse_bicep
from stackweight.parsers.azure.bicep.template import add_shared
from stackweight.parsers.azure.blanks import Blank, EvalError
from stackweight.parsers.azure.deployment import FileScope
from stackweight.parsers.azure.engine import Engine, RootValue
from stackweight.parsers.azure.evaluator import Env, failed
from stackweight.parsers.azure.files import join_path
from stackweight.parsers.azure.nodes import Literal, Node
from stackweight.parsers.azure.template import DeploymentTemplate

__all__ = ["read_bicepparam"]

_MAX_EXTENDS = 8
"""Longest chain of parameter files that build on each other."""


def read_bicepparam(
    engine: Engine, text: str, name: str, template: str, depth: int = 0
) -> dict[str, RootValue]:
    """Return the values a parameter file gives.

    Args:
        engine: Evaluates the expressions.
        text: The file's text.
        name: Its path from the stack root, or the full path of a file outside the stack.
        template: The template being read. A file that says ``using`` another template of the
            stack gives nothing.
        depth: How many files build on this one so far.
    """

    def warn(message: str, line: int) -> None:
        engine.files.warn("bicep_syntax", f"could not read part of the file: {message}", name, line)

    shared = DeploymentTemplate(name, "bicep")
    params: dict[str, Node] = {}
    out: dict[str, RootValue] = {}
    for item in parse_bicep(text, warn):
        match item.kind:
            case "param":
                params[item.name] = item.value or Literal(None)
            case "using" if item.text and _other_template(engine, name, item.text, template):
                return {}
            case "extends" if depth < _MAX_EXTENDS:
                try:
                    path = join_path(name, item.text)
                    base = engine.files.text(path)
                except EvalError as exc:
                    engine.files.warn("azure_parameters", str(exc), name, item.line)
                    continue
                out.update(read_bicepparam(engine, base, path, template, depth + 1))
            case _:
                add_shared(item, shared, name, engine.files.warn)
    scope = _ParameterScope(engine, shared, params)
    for key, node in params.items():
        value = engine.evaluator.attempt(node, Env(scope))
        if isinstance(value, Blank) and not value.identity and not value.key.startswith("secret:"):
            # Giving the parameter a value by hand fills the gap.
            value = Blank(
                f"param:{key.lower()}", key, value.reasons, value.params | {key}, value.refs
            )
        out[key] = RootValue(value, name)
    return out


def _other_template(engine: Engine, name: str, using: str, template: str) -> bool:
    try:
        path = join_path(name, using)
    except EvalError:
        return False
    return path != template and engine.files.exists(path)


class _ParameterScope(FileScope):
    """Names in a parameter file: its variables, imports and other parameters."""

    def __init__(
        self, engine: Engine, template: DeploymentTemplate, params: dict[str, Node]
    ) -> None:
        super().__init__(engine, template)
        self.params = params

    def symbol(self, name: str, env: Env) -> Any:  # noqa: ANN401
        """Return what an identifier names."""
        node = self.params.get(name)
        if node is None:
            return super().symbol(name, env)
        return self.engine.once(
            self.memo("param", name),
            lambda: self.engine.evaluator.eval(node, Env(self)),
            f"parameter {name}",
        )

    def context(self, name: str, args: list[Any], env: Env) -> Any:  # noqa: ANN401
        """Call the functions that only parameter files have."""
        match name.lower():
            case "readenvironmentvariable":
                if len(args) > 1:
                    return args[1]
                return failed(f"it is read from the environment variable {args[0]}")
            case "getsecret":
                reason = "the value is a key vault secret"
                return Blank("secret:keyvault", "secret", frozenset({reason}))
            case "externalinput":
                return failed("it is read from another tool when the template is deployed")
        return super().context(name, args, env)
