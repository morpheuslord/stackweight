"""Files that look like infrastructure code and that no finder can recognise.

A template saved as UTF-16, a manifest over the size limit or a link to a file elsewhere is not a
root of anything, so no parser ever sees it and none can say that its resources are missing. These
are found here by their name, their first bytes and what their text holds when it is read loosely.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator, Set
from pathlib import Path
from typing import Final

from stackweight.ingest.inventory import SKIPPED_DIRS
from stackweight.ingest.kubernetes import looks_like_kubernetes
from stackweight.ingest.tree import MAX_TEMPLATE_BYTES, loose_text
from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.kubernetes.documents import read_documents

__all__ = ["LINK_CODE", "UNREADABLE_CODE", "Unread"]

LINK_CODE: Final = "link_not_followed"
UNREADABLE_CODE: Final = "unreadable_file"

_VALUES: Final = (".auto.tfvars", ".auto.tfvars.json")
_CODE: Final = (".tf", ".tf.json", *_VALUES, ".yaml", ".yml", ".template", ".tpl")
_AZURE: Final = (".bicep", ".bicepparam")
_NAMES: Final = ("Kustomization", "terraform.tfvars")
_DATA: Final = (".json", ".jsonc")
_NOT_SOURCE: Final = frozenset({"node_modules", "site-packages", ".venv", "venv", ".terraform"})
_LOOKS: Final = re.compile(
    r"AWSTemplateFormatVersion|\"(?:aws:cloudformation:stack|cdk:cloud-assembly)\"|[\"']?Type[\"']?\s*:\s*[\"']?AWS::|deploymentTemplate\.json"
    r"|^(?:-[ \t]+|[ \t]+)(?:hosts|(?:ansible\.builtin\.)?import_playbook)\s*:",
    re.MULTILINE | re.IGNORECASE,
)
_AWS_TYPE: Final = re.compile(r"\bType\b.{0,5}\bAWS::?\w+::\w+")
_API: Final = re.compile(r"^[ {]*[\"']?apiVersion\b", re.MULTILINE)
_KIND: Final = re.compile(r"^[ {]*[\"']?kind\b|[\"']kind\b", re.MULTILINE)
_HOSTS: Final = re.compile(r"(?:^|[\s\[{,])[\"']?hosts\b", re.MULTILINE)
_WORK: Final = re.compile(r"\b(?:tasks|roles)\b")
_TEMPLATED: Final = re.compile(r"\{\{|\{%")
_ZEROS: Final = 0.3
"""Share of zero bytes above which text is UTF-16 without a mark."""


class Unread:
    """The files below ``base`` that hold code and that every finder may have to pass over."""

    def __init__(self, base: Path, wanted: Callable[[str], bool] | None = None) -> None:
        """Look at the names, the links and the encoding of every file.

        Args:
            base: The folder to look in.
            wanted: Says whether a file, relative to ``base``, is a part of the system; every
                file is when not given.
        """
        self._base = base
        self._found: list[StackWarning] = []
        self._signs: dict[str, str] = {}
        self._errors: dict[str, StackWarning | None] = {}
        for path in _entries(base):
            file = path.relative_to(base).as_posix()
            if wanted is None or wanted(file):
                self._look(path, file)

    def _look(self, path: Path, file: str) -> None:
        if path.is_symlink():
            found = _link(self._base, path, file)
        elif not path.is_file():
            return
        else:
            why, text = _why(path)
            found = _unreadable(file, why) if why is not None else None
            if why is None and (sign := _sign_of(path, text)) is not None:
                self._signs[file] = sign
        if found is not None:
            self._found.append(found)

    def warnings(self, known: Set[str]) -> list[StackWarning]:
        """Return a warning for each file that is not ``known``: read by a parser, or told."""
        out = [w for w in self._found if w.origin is None or w.origin.file not in known]
        for file in self._signs.keys() - known:
            if file not in self._errors:
                self._errors[file] = self._error(file)
            if (error := self._errors[file]) is not None:
                out.append(error)
        return out

    def _error(self, file: str) -> StackWarning | None:
        """Return what is wrong with a file that looks like code and that no parser took."""
        text = (self._base / file).read_text(encoding="utf-8-sig")
        problem = _json_error(text) if file.endswith(_DATA) else _yaml_error(text)
        if problem is None:
            return None
        return _unreadable(file, f"it looks like {self._signs[file]} and has an error: {problem}")


def _unreadable(file: str, why: str) -> StackWarning:
    message = f"{file} was not read: {why}"
    return StackWarning(code=UNREADABLE_CODE, message=message, origin=Origin(file=file))


def _sign_of(path: Path, text: str) -> str | None:
    """Return the format a file seems to be written in, however broken it is."""
    if not path.name.endswith((*_DATA, ".yaml", ".yml", ".template")):
        return None
    if _HOSTS.search(text) and _WORK.search(text):
        return "an Ansible playbook"
    if _TEMPLATED.search(text):
        return None  # another tool fills it in first
    if _AWS_TYPE.search(text) and "Properties" in text:
        return "a CloudFormation template"
    return "Kubernetes objects" if _API.search(text) and _KIND.search(text) else None


def _json_error(text: str) -> str | None:
    try:
        json.loads(text, strict=False)
    except ValueError as exc:
        return None if "Extra data" in str(exc) else str(exc)
    except RecursionError:
        return "it is nested too deeply"
    return None


def _yaml_error(text: str) -> str | None:
    return next((d.problem for d in read_documents(text) if d.problem is not None), None)


def _entries(base: Path) -> Iterator[Path]:
    """Yield files and links that can hold code, sorted, without following links."""
    skipped = SKIPPED_DIRS | _NOT_SOURCE
    for dirpath, dirnames, filenames in os.walk(base):
        directory = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in skipped)
        yield from (directory / d for d in dirnames if (directory / d).is_symlink())
        for name in sorted(filenames):
            if name.endswith((*_CODE, *_AZURE, *_DATA)) or name in _NAMES:
                yield directory / name


def _link(base: Path, path: Path, file: str) -> StackWarning | None:
    inside = path.resolve().is_relative_to(base)
    # What it leads to is read where it is; only a file that a folder needs is missing here.
    if inside and path.exists() and (path.is_dir() or path.name.endswith(_DATA)):
        return None
    message = (
        f"{file} is a link{'' if inside else ' out of the stack'}, and links are not followed. "
        "Put the file itself there to have it counted"
    )
    return StackWarning(code=LINK_CODE, message=message, origin=Origin(file=file), what=file)


def _why(path: Path) -> tuple[str | None, str]:
    """Return why a file cannot be read, when it is code by its name or content, and its text."""
    large = path.stat().st_size > MAX_TEMPLATE_BYTES
    with path.open("rb") as stream:
        raw = stream.read(MAX_TEMPLATE_BYTES)
    if large:
        text = raw.decode("utf-8", errors="ignore")
        size = MAX_TEMPLATE_BYTES // (1024 * 1024)
        why = f"it is larger than {size} MiB. Split it" if _holds_code(path, text) else None
        return why, ""
    text = loose_text(raw)
    if b"\0" not in raw and _is_utf8(raw):
        return None, text
    if path.name.endswith(_DATA) and not _holds_code(path, text):
        return None, ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw.count(b"\0") > len(raw) * _ZEROS:
        return "it is saved as UTF-16. Save it as UTF-8", ""
    return "it is not UTF-8 text. Save it as UTF-8", ""


def _is_utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _holds_code(path: Path, text: str) -> bool:
    if path.name.endswith(_AZURE) or _LOOKS.search(text):
        return True
    return looks_like_kubernetes(text, is_json=path.suffix == ".json")
