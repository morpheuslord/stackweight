"""Resolve input variable values with Terraform's precedence, and record unknown values.

Later sources win: the declared default, ``terraform.tfvars``, ``terraform.tfvars.json``,
``*.auto.tfvars`` and ``*.auto.tfvars.json`` in lexical order, the user's var files in the
order given, then per-scan overrides.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from lark.exceptions import LarkError

from stackweight.hiding.names import is_secret_name
from stackweight.hiding.values import Hider
from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.values import AttrValue, Origin, Source, Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.grammar import ExpressionSyntaxError, parse_expression
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    find_unknown,
    from_json_value,
)
from stackweight.parsers.terraform.hclvalues import to_json_value as plain
from stackweight.parsers.terraform.loader import (
    BlockKind,
    ModuleConfig,
    load_tfvars,
    syntax_message,
)
from stackweight.parsers.terraform.references import reference_keys
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.syntax import GetAttr, Name
from stackweight.parsers.terraform.vartypes import TypeConverter

NO_VALUE = "variable has no value: "
NOT_SHOWN = "its value does not fit its type, or is not known"
"""What is said about a secret in place of the error, which may quote it."""


def resolve_variables(
    module: ModuleConfig,
    root: Path,
    options: ParseOptions,
    evaluator: TerraformEvaluator,
    hider: Hider | None = None,
    broken: dict[Path, str] | None = None,
) -> dict[str, AttrValue]:
    """Return the value of every variable declared in ``module``, the root module.

    Args:
        module: the loaded root module.
        root: the stack root, used to make origins relative.
        options: var files and overrides chosen by the user.
        evaluator: evaluates tfvars expressions and ``optional()`` defaults.
        hider: hides the values of secret variables and remembers them.
        broken: gets the value files that could not be read, each with the reason.

    A variable with no value anywhere becomes ``AttrValue.unknown("variable has no value: x")``.
    A value that does not match the declared type becomes unknown with the reason.
    """
    declared = {b.labels[0]: b for b in module.blocks if b.kind is BlockKind.VARIABLE}
    values: dict[str, tuple[HclValue, Source, Origin | None]] = {}

    def give(name: str, value: HclValue, source: Source, origin: Origin | None) -> None:
        if name not in declared:
            return
        if value is None and not is_nullable(declared[name].body):
            values.pop(name, None)
            if "default" in declared[name].body:
                values[name] = defaults[name]
            return
        values[name] = (value, source, origin)

    for name, block in declared.items():
        if "default" in block.body:
            default = evaluator.evaluate(block.body["default"], Scope())
            values[name] = (default, Source.DEFAULT, block.origin)
    defaults = dict(values)
    for path in value_files(module.path, options):
        try:
            assignments = load_tfvars(path)
        except (LarkError, ValueError, RuntimeError, OSError) as exc:
            if broken is not None:
                broken[path] = _what_is_wrong(exc)
            continue
        file_origin = Origin(file=_relative(path, root))
        for name, expr in assignments.items():
            give(name, evaluator.evaluate(expr, Scope()), Source.VARIABLE, file_origin)
    for name, override in options.var_overrides.items():
        give(name, from_json_value(override), Source.OVERRIDE, None)
    converter = TypeConverter(lambda node: evaluator.evaluate_node(node, Scope()))
    out: dict[str, AttrValue] = {}
    for name, block in declared.items():
        if name not in values:
            out[name] = AttrValue.unknown(NO_VALUE + name, origin=block.origin)
            continue
        value, source, origin = values[name]
        typed = _typed(name, value, source, origin, block.body.get("type"), converter)
        out[name] = _hidden(name, typed, hider or Hider(), secret=is_sensitive(block.body))
    return out


def is_nullable(body: Mapping[str, object]) -> bool:
    """Whether null is a value of its own for a variable, and does not stand for the default."""
    return str(body.get("nullable", "true")).lower() != "false"


def is_sensitive(body: Mapping[str, object]) -> bool:
    """Whether a variable is declared ``sensitive`` (or ``ephemeral``, which is never kept)."""
    return any(str(body.get(k, "false")).lower() == "true" for k in ("sensitive", "ephemeral"))


def _hidden(name: str, value: AttrValue, hider: Hider, *, secret: bool) -> AttrValue:
    if value.is_unknown:
        if (secret or is_secret_name(name)) and not (value.reason or "").startswith(NO_VALUE):
            return AttrValue.unknown(f"variable {name}: {NOT_SHOWN}", origin=value.origin)
        return value
    kept = (hider.secret if secret else hider.named)(value.value, name)
    return value if kept == value.value else value.model_copy(update={"value": kept})


def _typed(
    name: str,
    value: HclValue,
    source: Source,
    origin: Origin | None,
    type_expr: object,
    converter: TypeConverter,
) -> AttrValue:
    try:
        value = converter.convert(value, type_expr)
    except (EvalError, ExpressionSyntaxError) as exc:
        return AttrValue.unknown(f"variable {name}: {exc}", origin=origin)
    unknown = find_unknown(value)
    if unknown is not None:
        return AttrValue.unknown(f"variable {name}: {unknown.reason_text()}", origin=origin)
    return AttrValue(value=plain(value), source=source, origin=origin)


def value_files(module_dir: Path, options: ParseOptions) -> list[Path]:
    """Return the variable files that exist, in precedence order (later wins)."""
    files = [module_dir / "terraform.tfvars", module_dir / "terraform.tfvars.json"]
    auto = [
        p
        for p in module_dir.iterdir()
        if p.is_file() and p.name.endswith((".auto.tfvars", ".auto.tfvars.json"))
    ]
    files.extend(sorted(auto, key=lambda p: p.name))
    files.extend(p if p.is_absolute() else module_dir / p for p in options.var_files)
    return [p for p in files if p.is_file()]


def _what_is_wrong(exc: Exception) -> str:
    if isinstance(exc, UnicodeDecodeError):
        return "it is not UTF-8 text"
    if isinstance(exc, OSError):
        return exc.strerror or "it cannot be read"
    return syntax_message(exc).removeprefix("could not parse file: ")


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def variable_unknown_records(values: dict[str, AttrValue]) -> list[UnknownRecord]:
    """Return a fillable record for every variable that has no value."""
    return [
        UnknownRecord(
            address=None,
            attribute=None,
            reason=value.reason or NO_VALUE + name,
            fillable=True,
            variable=name,
            depends_on_vars=[name],
        )
        for name, value in sorted(values.items())
        if value.is_unknown and (value.reason or "").startswith(NO_VALUE)
    ]


def unknown_record_for(
    address: str | None,
    attribute: str | None,
    expr: object,
    evaluation: Evaluation,
    *,
    static_vars: bool = True,
) -> UnknownRecord:
    """Describe an unknown attribute value for the unknowns list.

    ``variable`` is set when ``expr`` is exactly ``var.<name>`` in the root module;
    ``depends_on_vars`` lists every root variable the expression reads, directly or through
    locals and module inputs. The record is fillable when every reason is a variable without a
    value. Pass ``static_vars=False`` in child modules, where ``var.*`` names are module inputs.
    """
    unknown = find_unknown(evaluation.value) or Unknown.of("value is unknown")
    direct: set[str] = set()
    if static_vars:
        direct = {k.removeprefix("var.") for k in reference_keys(expr) if k.startswith("var.")}
    depends = sorted(direct | set(evaluation.variables))
    return UnknownRecord(
        address=address,
        attribute=attribute,
        reason=unknown.reason_text(),
        fillable=all(r.startswith(NO_VALUE) for r in unknown.reasons),
        variable=_bare_variable(expr) if static_vars else None,
        depends_on_vars=depends,
    )


def _bare_variable(expr: object) -> str | None:
    if not isinstance(expr, str):
        return None
    try:
        node = parse_expression(expr)
    except ExpressionSyntaxError:
        return None
    if isinstance(node, GetAttr) and node.obj == Name("var"):
        return node.name
    return None
