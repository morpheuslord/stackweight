"""Load the blocks of one Terraform module directory.

python-hcl2 8.3 (``hcl2.loads`` with ``SerializationOptions(with_meta=True)``) returns blocks
as dicts carrying ``__is_block__``, ``__start_line__`` and ``__end_line__``. Attribute values
come back as HCL source text: quoted templates keep their quotes (``'"prod"'``), other
expressions are wrapped as ``${...}``, and numbers, booleans and null are plain Python values.
Line numbers come from ``__start_line__``, so origins point at the line of the block header.
python-hcl2 does not report per-attribute lines. ``.tf.json`` files are read with ``json`` and
carry no line numbers.

After normalisation every string in a body is HCL expression source: ``${...}`` wrappers are
removed, nested blocks are dicts marked with ``BLOCK_MARKER`` (labels under ``LABELS_KEY``),
and object keys that are expressions keep the ``${...}`` wrapper.
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

import hcl2
from hcl2.transformer import RuleTransformer
from hcl2.utils import SerializationOptions
from lark.exceptions import LarkError, UnexpectedInput
from pydantic import BaseModel, ConfigDict, Field

from stackweight.characters import load_json
from stackweight.ingest.tree import MAX_TEMPLATE_BYTES
from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.terraform.overrides import (
    LABELS,
    MARKER,
    apply_overrides,
    is_override_file,
)
from stackweight.parsers.terraform.textscan import quote_template, quoted_heredocs
from stackweight.parsers.terraform.transforming import bind_rules

BLOCK_MARKER = MARKER
LABELS_KEY = LABELS
_META_KEYS = frozenset({"__is_block__", "__start_line__", "__end_line__", "__comments__"})
_HCL_OPTIONS = SerializationOptions(with_meta=True, with_comments=False, preserve_heredocs=True)

# In .tf.json a nested object can be a block or a map attribute; without provider schemas we
# treat objects as blocks except for these attributes, which are maps on every provider.
_JSON_MAP_ATTRIBUTES = frozenset(
    {"tags", "tags_all", "labels", "metadata", "environment", "variables", "default_tags"}
    | {"for_each"}
)


class BlockKind(StrEnum):
    """Top-level block types the parser reads. Other block types are ignored."""

    VARIABLE = "variable"
    LOCALS = "locals"
    RESOURCE = "resource"
    DATA = "data"
    MODULE = "module"
    PROVIDER = "provider"
    OUTPUT = "output"
    TERRAFORM = "terraform"


_LABEL_COUNT = {
    BlockKind.VARIABLE: 1,
    BlockKind.LOCALS: 0,
    BlockKind.RESOURCE: 2,
    BlockKind.DATA: 2,
    BlockKind.MODULE: 1,
    BlockKind.PROVIDER: 1,
    BlockKind.OUTPUT: 1,
    BlockKind.TERRAFORM: 0,
}


class RawBlock(BaseModel):
    """One top-level block with its labels, normalised body and origin."""

    model_config = ConfigDict(extra="forbid")

    kind: BlockKind
    labels: tuple[str, ...]
    body: dict[str, Any]
    origin: Origin


class ModuleConfig(BaseModel):
    """Every block of one module directory, after override files were merged."""

    model_config = ConfigDict(extra="forbid")

    path: Path
    blocks: list[RawBlock]
    files: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    warnings: list[StackWarning] = Field(default_factory=list)


_NAMED_ONCE = frozenset({BlockKind.RESOURCE, BlockKind.DATA, BlockKind.MODULE})


def unwrap_expression(value: str) -> str:
    """Strip the ``${...}`` wrapper python-hcl2 puts around non-template expressions."""
    if value.startswith("${") and value.endswith("}"):
        return value[2:-1]
    return value


def load_module(path: Path, root: Path) -> ModuleConfig:
    """Load every ``.tf`` and ``.tf.json`` file in ``path`` (not recursive).

    Files that fail to parse become ``hcl_syntax`` warnings and the rest still load. Override
    files (``override.tf``, ``*_override.tf`` and their JSON forms) are merged last, in lexical
    order, per Terraform's override rules.

    Args:
        path: the module directory.
        root: the stack root, used to make origins relative.
    """
    files = sorted(p for p in path.iterdir() if p.is_file() and _is_config_file(p.name))
    config = ModuleConfig(path=path, blocks=[])
    primary: list[RawBlock] = []
    overrides: list[RawBlock] = []
    for file in files:
        rel = file.relative_to(root).as_posix()
        blocks = _load_file(file, rel, config)
        if blocks is None:
            config.skipped.append(rel)
            continue
        config.files.append(rel)
        (overrides if is_override_file(file.name) else primary).extend(blocks)
    _warn_about_repeats(primary, config.warnings)
    config.blocks = apply_overrides(primary, overrides, config.warnings)
    return config


def _warn_about_repeats(blocks: list[RawBlock], warnings: list[StackWarning]) -> None:
    """Warn about a name declared twice, which Terraform refuses: only one of the two counts."""
    seen: dict[tuple[BlockKind, tuple[str, ...]], Origin] = {}
    for block in blocks:
        if block.kind not in _NAMED_ONCE:
            continue
        first = seen.setdefault((block.kind, block.labels), block.origin)
        if first is not block.origin:
            name = ".".join(block.labels)
            what = f"{block.kind.value} {name}"
            place = first.file if first.line is None else f"{first.file}:{first.line}"
            message = (
                f"{what} is declared here and in {place}. Terraform refuses that, and only one "
                "of them is counted. Rename or remove one"
            )
            warnings.append(
                StackWarning(code="declared_twice", message=message, origin=block.origin, what=what)
            )


def load_tfvars(path: Path) -> dict[str, Any]:
    """Load a ``.tfvars`` or ``.tfvars.json`` file into normalised attribute expressions.

    Raises:
        LarkError: when an HCL tfvars file has a syntax error.
        ValueError: when a JSON tfvars file is not valid JSON, or holds no object.
    """
    text = path.read_text(encoding="utf-8-sig")
    if path.name.endswith(".json"):
        data = load_json(text)
        if not isinstance(data, dict):
            msg = "expected an object with a value for each variable"
            raise ValueError(msg)
        return {k: _json_literal(v) for k, v in data.items() if k != "//"}
    raw = _read_hcl(text)
    return {k: _normalise(v) for k, v in raw.items() if k not in _META_KEYS}


@lru_cache(maxsize=1)
def _rules() -> RuleTransformer:
    return bind_rules(RuleTransformer())


def _read_hcl(text: str) -> dict[str, Any]:
    """Return what ``hcl2.loads`` returns, with one transformer for every file."""
    rules = _rules().transform(hcl2.parses_to_tree(text))
    read: dict[str, Any] = hcl2.serialize(rules, serialization_options=_HCL_OPTIONS)
    return read


def _is_config_file(name: str) -> bool:
    return name.endswith((".tf", ".tf.json"))


def _load_file(file: Path, rel: str, config: ModuleConfig) -> list[RawBlock] | None:
    if file.stat().st_size > MAX_TEMPLATE_BYTES:
        message = f"it is larger than {MAX_TEMPLATE_BYTES // (1024 * 1024)} MiB. Split it"
        config.warnings.append(
            StackWarning(code="unreadable_file", message=message, origin=Origin(file=rel))
        )
        return None
    try:
        text = file.read_text(encoding="utf-8-sig")
    except (UnicodeDecodeError, OSError) as exc:
        config.warnings.append(
            StackWarning(code="unreadable_file", message=str(exc), origin=Origin(file=rel))
        )
        return None
    try:
        if file.name.endswith(".json"):
            return _blocks_from_json(load_json(text), rel)
        return _blocks_from_hcl(_read_hcl(text), rel)
    except (LarkError, ValueError, RuntimeError) as exc:  # hcl2 raises RuntimeError on repeats
        line = exc.line if isinstance(exc, UnexpectedInput) else getattr(exc, "lineno", None)
        message = syntax_message(exc)
        config.warnings.append(
            StackWarning(code="hcl_syntax", message=message, origin=Origin(file=rel, line=line))
        )
        return None


def syntax_message(exc: Exception) -> str:
    """Return why a file of Terraform could not be parsed, with the place when it is known."""
    if isinstance(exc, UnexpectedInput):
        return f"could not parse file: unexpected input at line {exc.line}, column {exc.column}"
    if isinstance(exc, RecursionError):
        return "could not parse file: nested too deeply"
    if isinstance(exc, json.JSONDecodeError):
        return f"could not parse file: {exc.msg} at line {exc.lineno}, column {exc.colno}"
    return f"could not parse file: {exc}"


def _blocks_from_hcl(data: dict[str, Any], rel: str) -> list[RawBlock]:
    out: list[RawBlock] = []
    for key, entries in data.items():
        if key not in BlockKind.__members__.values() or not isinstance(entries, list):
            continue
        kind = BlockKind(key)
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            labels, body = _flatten(entry)
            if len(labels) != _LABEL_COUNT[kind]:
                continue
            line = body.get("__start_line__")
            out.append(
                RawBlock(
                    kind=kind,
                    labels=tuple(labels),
                    body=_normalise_body(body),
                    origin=Origin(file=rel, line=line if isinstance(line, int) else None),
                )
            )
    return out


def _flatten(entry: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Peel the label keys python-hcl2 nests around a block body."""
    labels: list[str] = []
    while BLOCK_MARKER not in entry and len(entry) == 1:
        label, inner = next(iter(entry.items()))
        if not isinstance(inner, dict):
            break
        labels.append(_unquote(label))
        entry = inner
    return labels, entry


def _is_block_entry(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if BLOCK_MARKER in value:
        return True
    return len(value) == 1 and _is_block_entry(next(iter(value.values())))


def _normalise_body(body: dict[str, Any]) -> dict[str, Any]:
    return {k: _normalise(v) for k, v in body.items() if k not in _META_KEYS}


def _normalise(value: Any) -> Any:  # noqa: ANN401  # python-hcl2 output is untyped
    if isinstance(value, str):
        return unwrap_expression(quoted_heredocs(value))
    if isinstance(value, list):
        if value and all(_is_block_entry(v) for v in value):
            return [_normalise_block(v) for v in value]
        return [_normalise(v) for v in value]
    if isinstance(value, dict):
        return {_object_key(k): _normalise(v) for k, v in value.items() if k not in _META_KEYS}
    return value


def _normalise_block(entry: dict[str, Any]) -> dict[str, Any]:
    labels, body = _flatten(entry)
    block: dict[str, Any] = {BLOCK_MARKER: True}
    if labels:
        block[LABELS_KEY] = labels
    block.update(_normalise_body(body))
    return block


def _object_key(key: str) -> str:
    if key.startswith("${"):
        return key
    return _unquote(key)


def _unquote(label: str) -> str:
    if len(label) >= 2 and label[0] == '"' and label[-1] == '"':
        decoded = load_json(label)
        return decoded if isinstance(decoded, str) else label
    return label


def _blocks_from_json(data: Any, rel: str) -> list[RawBlock]:  # noqa: ANN401  # JSON input
    if not isinstance(data, dict):
        msg = "top level of a .tf.json file must be an object"
        raise ValueError(msg)
    out: list[RawBlock] = []
    for key, value in data.items():
        if key not in BlockKind.__members__.values():
            continue
        kind = BlockKind(key)
        for labels, body in _json_label_walk(value, _LABEL_COUNT[kind], []):
            blocky = kind in (BlockKind.RESOURCE, BlockKind.DATA, BlockKind.PROVIDER)
            out.append(
                RawBlock(
                    kind=kind,
                    labels=tuple(labels),
                    body=_json_body(body, blocky=blocky) | _json_sources(kind, body),
                    origin=Origin(file=rel),
                )
            )
    return out


def _json_sources(kind: BlockKind, body: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments whose text is not a template, as HCL expression source.

    JSON syntax writes a type constraint and a reference to a provider or to a resource it
    depends on without ``${}``. A variable's default is a value as it stands.
    """
    out: dict[str, Any] = {}
    if kind is BlockKind.VARIABLE:
        if "default" in body:
            out["default"] = _json_literal(body["default"])
        names: tuple[str, ...] = ("type",)
    elif kind is BlockKind.MODULE:
        names = ("providers", "depends_on")
    else:
        names = ("provider", "depends_on")
    out |= {k: _json_source(body[k]) for k in names if k in body}
    return out


def _json_source(value: Any) -> Any:  # noqa: ANN401  # JSON input
    if isinstance(value, str):
        return unwrap_expression(value)
    if isinstance(value, list):
        return [_json_source(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_source(v) for k, v in value.items() if k != "//"}
    return value


def _json_literal(value: Any) -> Any:  # noqa: ANN401  # JSON input
    """Return a value whose texts hold no templates as HCL source."""
    if isinstance(value, str):
        return quote_template(value.replace("${", "$${").replace("%{", "%%{"))
    if isinstance(value, list):
        return [_json_literal(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_literal(v) for k, v in value.items()}
    return value


def _json_label_walk(
    value: Any,  # noqa: ANN401  # JSON input
    depth: int,
    labels: list[str],
) -> list[tuple[list[str], dict[str, Any]]]:
    if isinstance(value, list):
        return [pair for item in value for pair in _json_label_walk(item, depth, labels)]
    if not isinstance(value, dict):
        return []
    if depth == 0:
        return [(labels, value)]
    return [
        pair
        for key, inner in value.items()
        if key != "//"
        for pair in _json_label_walk(inner, depth - 1, [*labels, key])
    ]


def _json_body(body: dict[str, Any], *, blocky: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in body.items():
        if key == "//":
            continue
        if key == "dynamic" and isinstance(value, dict):
            out[key] = [_json_dynamic(label, spec) for label, spec in value.items()]
        elif blocky and key not in _JSON_MAP_ATTRIBUTES and _json_blocklike(value):
            items = value if isinstance(value, list) else [value]
            out[key] = [{BLOCK_MARKER: True, **_json_body(i, blocky=True)} for i in items]
        else:
            out[key] = _json_value(value)
    return out


def _json_dynamic(label: str, spec: Any) -> dict[str, Any]:  # noqa: ANN401  # JSON input
    spec = spec[0] if isinstance(spec, list) and spec else spec
    spec = spec if isinstance(spec, dict) else {}
    body = _json_body(spec, blocky=True)
    if "iterator" in spec:
        body["iterator"] = _json_source(spec["iterator"])
    return {BLOCK_MARKER: True, LABELS_KEY: [label], **body}


def _json_blocklike(value: object) -> bool:
    if isinstance(value, dict):
        return True
    return isinstance(value, list) and bool(value) and all(isinstance(v, dict) for v in value)


def _json_value(value: Any) -> Any:  # noqa: ANN401  # JSON input
    if isinstance(value, str):
        return quote_template(value)
    if isinstance(value, list):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items() if k != "//"}
    return value
