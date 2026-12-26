"""Read parameter files: the values a template is deployed with.

These shapes are read, in JSON or YAML:

- the AWS CLI's list of ``{"ParameterKey": ..., "ParameterValue": ...}``;
- the list of ``"Key=Value"`` strings of ``aws cloudformation deploy``;
- CodePipeline's template configuration, ``{"Parameters": {...}}``;
- a plain map of names to values.

``samconfig.toml`` gives the parameters, the region and the stack name of ``sam deploy``. See
https://docs.aws.amazon.com/cli/latest/reference/cloudformation/create-stack.html,
https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/continuous-delivery-codepipeline-cfn-artifacts.html
and
https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/serverless-sam-cli-config.html.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from stackweight.errors import StackweightError
from stackweight.parsers.cloudformation.loader import TemplateError
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = [
    "DEFAULT_SECTION",
    "ParameterFileError",
    "conventional_files",
    "read_parameters",
    "read_sam_config",
]

_ENDINGS: Final = ("", ".json", ".yaml", ".yml")
_SUFFIXES: Final = (".template", ".json", ".yaml", ".yml", ".template")
_MARKS: Final = ("parameters", "params", "parameter", "param")
_FOLDERS: Final = ("parameters", "params", "config")
_ASSIGNED: Final = re.compile(r"\s*(?:(\w+)=(\"(?:[^\"\\]|\\.)*\"|'[^']*'|\S*))")
_MAX_BYTES: Final = 1024 * 1024
DEFAULT_SECTION: Final = "default"
"""The environment that the SAM command line uses when it is given none."""


class ParameterFileError(StackweightError):
    """A parameter file could not be read."""


def read_parameters(path: Path) -> dict[str, Any]:
    """Return the values in a parameter file.

    Raises:
        ParameterFileError: The file is not in one of the known shapes.
    """
    try:
        found = _parameters(load_yaml(_text(path), timestamps_as_text=True))
    except (YamlLoadError, TemplateError) as exc:
        raise ParameterFileError(str(exc)) from None
    if found is None:
        msg = "not a list of ParameterKey and ParameterValue, nor a map of parameters"
        raise ParameterFileError(msg)
    return found


def _text(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_BYTES:
            msg = "larger than 1 MiB"
            raise ParameterFileError(msg)
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        msg = "not UTF-8 text"
        raise ParameterFileError(msg) from None
    except OSError as exc:
        raise ParameterFileError(exc.strerror or "cannot be read") from None


def _parameters(data: Any) -> dict[str, Any] | None:  # noqa: ANN401
    if isinstance(data, list):
        out: dict[str, Any] = {}
        for item in data:
            if isinstance(item, str) and "=" in item:
                key, _, value = item.partition("=")
                out[key.strip()] = value
            elif isinstance(item, Mapping) and isinstance(item.get("ParameterKey"), str):
                if "ParameterValue" in item:
                    out[item["ParameterKey"]] = item["ParameterValue"]
            else:
                return None
        return out
    if not isinstance(data, Mapping):
        return None
    inner = data.get("Parameters", data)
    if isinstance(inner, list):
        return _parameters(inner)
    if not isinstance(inner, Mapping) or any(isinstance(v, Mapping) for v in inner.values()):
        return None
    return {str(k): v for k, v in inner.items()}


def conventional_files(template: Path) -> list[Path]:
    """Return the parameter files beside a template whose names say they belong to it.

    For ``shop.yaml``: ``shop.parameters.json``, ``shop-params.yaml``, ``parameters.json``,
    ``parameters/shop.json`` and the like. Environment files (``shop-prod.parameters.json``)
    are not picked, because the template does not say which environment to use.
    """
    stem = template.name
    for suffix in _SUFFIXES:
        stem = stem.removesuffix(suffix)
    folder = template.parent
    names = [f"{stem}{mark}{word}" for word in _MARKS for mark in (".", "-", "_")]
    places = [folder / f"{n}{e}" for n in names for e in _ENDINGS]
    places += [folder / d / f"{n}{e}" for d in _FOLDERS for n in (stem, *names) for e in _ENDINGS]
    own = [p for p in places if _regular(p)]
    if own:
        return own
    shared = [folder / f"{word}{e}" for word in _MARKS for e in _ENDINGS]
    return [p for p in shared if _regular(p)]


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def read_sam_config(
    path: Path, name: str = DEFAULT_SECTION
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return the parameters and settings of one environment of a ``samconfig.toml``.

    Args:
        path: The file.
        name: The environment, as ``sam deploy --config-env`` takes it.

    Returns:
        Parameter values, and the ``region`` and ``stack_name`` when they are set.

    Raises:
        ParameterFileError: The file is not valid TOML.
    """
    try:
        data = tomllib.loads(_text(path))
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise ParameterFileError(str(exc)) from None
    settings: dict[str, Any] = {}
    environment = data.get(name)
    for command in ("global", "deploy"):
        section = environment.get(command) if isinstance(environment, Mapping) else None
        found = section.get("parameters") if isinstance(section, Mapping) else None
        if isinstance(found, Mapping):
            settings.update(found)
    given = settings.get("parameter_overrides", [])
    texts = given if isinstance(given, list) else [given]
    parameters: dict[str, Any] = {}
    for text in texts:
        if isinstance(text, Mapping):
            parameters.update({str(k): str(v) for k, v in text.items()})
        elif isinstance(text, str):
            parameters.update(_assignments(text, whole=isinstance(given, list)))
    own = {k: v for k in ("region", "stack_name") if isinstance(v := settings.get(k), str) and v}
    return parameters, own


def _assignments(text: str, *, whole: bool) -> dict[str, str]:
    """Read ``Key=Value`` pairs; ``whole`` text is one pair whose value may hold spaces."""
    if whole:
        key, equals, value = text.partition("=")
        return {key.strip(): value.strip().strip("\"'")} if equals else {}
    return {m[1]: m[2].strip("\"'").replace('\\"', '"') for m in _ASSIGNED.finditer(text)}
