"""Which framework a file with values is for.

A person names files with ``--var-file`` for the whole stack, whatever it is made of. Each goes to
the readers that it can be for, by its name and, where that leaves several, by what it holds: a list
of ``ParameterKey`` is for a CloudFormation template and says nothing to Terraform. A file that
nobody could read goes to one of them only, so it is told once.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Final

from stackweight.characters import load_json
from stackweight.models.parsed_stack import Framework
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = ["VALUE_FILE_CODES", "readers_of", "takers"]

VALUE_FILE_CODES: Final = frozenset(
    {
        "azure_parameters",
        "helm_values",
        "parameter_file_unreadable",
        "var_file_missing",
        "var_file_outside_stack",
        "var_file_unreadable",
        "var_file_unused",
    }
)
"""Warnings about a file with values that was not used, or not whole."""

_AWS: Final[tuple[Framework, ...]] = ("cloudformation", "cdk")
_AZURE: Final[tuple[Framework, ...]] = ("arm", "bicep")
_BY_NAME: Final[tuple[tuple[tuple[str, ...], tuple[Framework, ...]], ...]] = (
    ((".tfvars", ".tfvars.json"), ("terraform",)),
    ((".bicepparam",), _AZURE),
    ((".jsonc",), _AZURE),
    ((".yaml", ".yml"), (*_AWS, "kubernetes")),
    ((".json",), (*_AWS, *_AZURE, "terraform")),
)
_TERRAFORM: Final[tuple[Framework, ...]] = ("terraform",)
_MARK: Final = {True: "=", False: "ParameterKey"}
"""What an entry of a parameter list has in it: ``Key=Value``, or an object with two names."""
_ANY_NAME: Final[tuple[Framework, ...]] = (*_AWS, "terraform")
_LARGEST: Final = 1024 * 1024


def takers(name: str) -> tuple[Framework, ...]:
    """Return the frameworks that a file with this name can be for."""
    lower = name.lower()
    return next((who for ends, who in _BY_NAME if lower.endswith(ends)), _ANY_NAME)


def readers_of(path: Path, name: str, present: Collection[Framework]) -> frozenset[Framework]:
    """Return the frameworks of a stack that a file with values is for.

    Args:
        path: Where the file is.
        name: Its name.
        present: The frameworks that the stack holds.

    Returns:
        None of them when the file is for something else.
    """
    able = [f for f in takers(name) if f in present]
    if len(able) < 2:
        return frozenset(able)
    fits = [f for f in able if f in _by_content(path)]
    if fits:
        return frozenset(fits)
    # Nobody can read it. The first says so; CloudFormation and CDK read files alike.
    return frozenset(f for f in able if f == able[0] or {f, able[0]} <= set(_AWS))


def _by_content(path: Path) -> Collection[Framework]:
    """Return what a file is for by what it holds; nothing when it cannot be told."""
    json = path.name.lower().endswith(".json")
    try:
        if path.stat().st_size > _LARGEST:
            return ()
        text = path.read_text(encoding="utf-8-sig")
        data = load_json(text) if json else load_yaml(text, timestamps_as_text=True)
    except YamlLoadError:
        return () if path.name.lower().endswith((".yaml", ".yml")) else _TERRAFORM
    except (OSError, ValueError, RecursionError):
        return ()
    if isinstance(data, list):
        return _AWS if data and _is_parameter_list(data) else ()
    if isinstance(data, str):  # name = "value", as Terraform writes it
        return _TERRAFORM
    if not isinstance(data, Mapping):
        return ()
    if _is_azure(data):
        return _AZURE
    if isinstance(data.get("Parameters"), Mapping | list):
        return _AWS
    terraform = _TERRAFORM if json else ()  # it reads no YAML
    if any(isinstance(v, Mapping) for v in data.values()):
        return (*_AZURE, "kubernetes", *terraform)
    return (*_AWS, *_AZURE, "kubernetes", *terraform)


def _is_parameter_list(items: Iterable[object]) -> bool:
    return all(isinstance(i, str | Mapping) and _MARK[isinstance(i, str)] in i for i in items)


def _is_azure(data: Mapping[object, object]) -> bool:
    if "deploymentparameters" in str(data.get("$schema", "")).lower():
        return True
    values = data.get("parameters")
    return isinstance(values, Mapping) and any(
        isinstance(v, Mapping) and ("value" in v or "reference" in v) for v in values.values()
    )
