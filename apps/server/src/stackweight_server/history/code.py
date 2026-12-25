"""The lines between two versions, with what each edit costs beside them.

When both versions kept their files, the lines are the ones people wrote. When one did not, as
with pushes that send results only, they are rebuilt from the settings that were read: each
resource as a block, with the settings that differ.
"""

from __future__ import annotations

import difflib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Final, Literal

from stackweight.history.edits import attribute_changes
from stackweight.history.model import AttributeChange, Change, Step
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue
from stackweight_server.history.views import ChangeCode, CodeFile, CodeHunk, CodeLine

CONTEXT: Final = 3
"""Unchanged lines shown around a change."""
MOST_LINES: Final = 2000
"""Most lines shown of one file."""
MOST_FILES: Final = 300
MOST_VALUE: Final = 200
_NO_FILE: Final = "(no file)"

type _Texts = dict[Literal["+", "-"], list[str]]
"""The lines of a file on each side."""
type _Place = tuple[str, Literal["+", "-"], int]
"""A file, the side of the comparison and a line number on it."""


# -- the lines people wrote --------------------------------------------------------------------


def hunks_of(before: list[str], after: list[str]) -> tuple[list[CodeHunk], bool]:
    """Return the lines that differ with some around them, and whether some were left out."""
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=len(before) > MOST_LINES)
    out: list[CodeHunk] = []
    shown = 0
    for group in matcher.get_grouped_opcodes(CONTEXT):
        lines: list[CodeLine] = []
        for tag, a1, a2, b1, b2 in group:
            if tag == "equal":
                lines.extend(CodeLine(op=" ", text=t) for t in before[a1:a2])
                continue
            lines.extend(CodeLine(op="-", text=t) for t in before[a1:a2])
            lines.extend(CodeLine(op="+", text=t) for t in after[b1:b2])
        room = MOST_LINES - shown
        if room <= 0:
            return out, True
        out.append(
            CodeHunk(before_start=group[0][1] + 1, after_start=group[0][3] + 1, lines=lines[:room])
        )
        shown += len(lines)
        if len(lines) > room:
            return out, True
    return out, False


def _status(before: str | None, after: str | None) -> Literal["added", "removed", "changed"]:
    if before is None:
        return "added"
    return "removed" if after is None else "changed"


def lines_of_files(
    before: Mapping[str, str], after: Mapping[str, str], change: Change | None
) -> ChangeCode:
    """Return the difference between two sets of files."""
    files: list[CodeFile] = []
    texts: dict[str, _Texts] = {}
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        lines = (old or "").splitlines(), (new or "").splitlines()
        texts[path] = {"-": lines[0], "+": lines[1]}
        hunks, cut = hunks_of(*lines)
        files.append(CodeFile(path=path, status=_status(old, new), hunks=hunks, truncated=cut))
        if len(files) == MOST_FILES:
            break
    return ChangeCode(source="files", files=_with_costs(files, texts, change))


def _places(step: Step) -> list[_Place]:
    """Return where a step was edited, the most exact place first."""
    sides: tuple[Literal["+", "-"], ...] = ("-",) if step.kind == "remove" else ("+", "-")
    spots = [(a.file, a.line) for a in step.attributes] + [(step.file, step.line)]
    return [
        (file, side, line) for side in sides for file, line in spots if file and line is not None
    ]


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip())


def _end(lines: Sequence[str], start: int) -> int:
    """Return the last line of the block that starts at ``start``, both counted from 1.

    A block goes on as long as its lines are indented deeper, and has the bracket that closes
    it. A YAML document whose keys start at the margin goes on to the next ``---``.
    """
    if not 1 <= start <= len(lines):
        return start
    first = lines[start - 1]
    if not _indent(first) and re.fullmatch(r"\w+:\s*\S.*", first):
        rest = (i for i in range(start, len(lines)) if lines[i].startswith("---"))
        return next(rest, len(lines))
    for i in range(start, len(lines)):
        text = lines[i].strip()
        if text and _indent(lines[i]) <= _indent(first):
            return i + 1 if text[0] in "}])" else i
    return len(lines)


def _nearest(file: CodeFile, side: Literal["+", "-"], line: int, last: int) -> CodeLine | None:
    """Return the first changed line on one side from ``line`` to ``last``."""
    best: tuple[int, CodeLine] | None = None
    for hunk in file.hunks:
        at = hunk.after_start if side == "+" else hunk.before_start
        for code in hunk.lines:
            if code.op == side and line <= at <= last and (best is None or at < best[0]):
                best = at, code
            if code.op in (" ", side):
                at += 1
    return best[1] if best is not None else None


def _with_costs(
    files: list[CodeFile], texts: Mapping[str, _Texts], change: Change | None
) -> list[CodeFile]:
    """Put each edit, and what followed from it, on the line that was edited.

    An edit is looked for within its own block only. One that was made elsewhere, such as in a
    variable, has no line of its own here, and never takes that of its neighbour.
    """
    if change is None:
        return files
    by_path = {f.path: f for f in files}
    effects: dict[str, list[Step]] = {}
    for step in change.steps:
        if step.kind in ("add", "remove", "change"):
            effects.setdefault(step.id, []).insert(0, step)
        elif step.caused_by is not None:
            effects.setdefault(step.caused_by, []).append(step)
    marks: dict[int, tuple[CodeLine, list[Step]]] = {}
    totals: dict[str, Decimal] = {}
    for steps in effects.values():
        for path, side, line in _places(steps[0]):
            file = by_path.get(path)
            found = (
                _nearest(file, side, line, _end(texts[path][side], line))
                if file is not None
                else None
            )
            if file is None or found is None:
                continue
            marks.setdefault(id(found), (found, []))[1].extend(steps)
            known = [s.usd for s in steps if s.usd is not None]
            if known:
                totals[path] = totals.get(path, Decimal(0)) + sum(known, Decimal(0))
            break
    for code, steps in marks.values():
        code.step_ids = [s.id for s in steps]
        known = [s.usd for s in steps if s.usd is not None]
        code.usd = sum(known, Decimal(0)) if known else None
    for path, usd in totals.items():
        by_path[path].usd = usd
    return files


# -- lines rebuilt from settings ---------------------------------------------------------------


def _shown(value: JSONValue) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= MOST_VALUE else f"{text[:MOST_VALUE]}..."


def _setting(op: Literal["+", "-"], name: str, value: JSONValue) -> CodeLine:
    return CodeLine(op=op, text=f"  {name} = {_shown(value)}")


def _block(
    before: Resource | None, after: Resource | None, edits: Sequence[AttributeChange]
) -> list[CodeLine]:
    resource = after or before
    if resource is None:  # pragma: no cover - callers pass at least one side
        return []
    head = f'{resource.type} "{resource.name}" {{'
    if before is None or after is None:
        op: Literal["+", "-"] = "+" if before is None else "-"
        known = sorted(resource.attributes.items())
        return [
            CodeLine(op=op, text=head),
            *(
                _setting(op, name, v.value)
                for name, v in known
                if not v.is_unknown and v.value is not None
            ),
            CodeLine(op=op, text="}"),
        ]
    lines = [CodeLine(op=" ", text=head)]
    for edit in edits:
        if edit.before is not None:
            lines.append(_setting("-", edit.name, edit.before))
        if edit.after is not None:
            lines.append(_setting("+", edit.name, edit.after))
    return [*lines, CodeLine(op=" ", text="}")]


def _line_of(resource: Resource | None) -> int:
    ref = resource.source_ref if resource is not None else None
    return ref.line or 1 if ref is not None else 1


def _pairs(
    before: ParsedStack, after: ParsedStack, change: Change | None
) -> Iterable[tuple[Resource | None, Resource | None]]:
    """Pair the resources of two stacks as the comparison did, or by address without one."""
    old = {r.address: r for r in before.resources if r.mode == "managed"}
    new = {r.address: r for r in after.resources if r.mode == "managed"}
    names = {
        r.address: r.before_address
        for r in (change.resources if change is not None else [])
        if r.before_address is not None
    }
    for address, resource in new.items():
        yield old.pop(names.get(address, address), None), resource
    for resource in old.values():
        yield resource, None


def lines_of_settings(before: ParsedStack, after: ParsedStack, change: Change | None) -> ChangeCode:
    """Return the difference between two stacks as blocks with the settings that differ."""
    steps: dict[str, list[Step]] = {}
    for step in change.steps if change is not None else []:
        if step.address is not None and step.kind in ("add", "remove", "change"):
            follows = [s for s in change.steps if s.caused_by == step.id] if change else []
            steps.setdefault(step.address, []).extend([step, *follows])
    blocks: dict[str, list[tuple[int, CodeHunk, list[Step]]]] = {}
    sides: dict[str, set[str]] = {}
    for old, new in _pairs(before, after, change):
        edits = attribute_changes(old, new) if old is not None and new is not None else []
        shown = new or old
        if shown is None:
            continue
        ref = shown.source_ref
        path = ref.file if ref is not None else _NO_FILE
        kinds = sides.setdefault(path, set())
        if old is not None and new is not None and not edits:
            kinds.add("same")
            continue
        kinds.add("added" if old is None else "removed" if new is None else "changed")
        lines = _block(old, new, edits)
        mine = steps.get(shown.address, [])
        if mine:
            marked = next((c for c in lines if c.op != " "), lines[0])
            known = [s.usd for s in mine if s.usd is not None]
            marked.step_ids = [s.id for s in mine]
            marked.usd = sum(known, Decimal(0)) if known else None
        hunk = CodeHunk(before_start=_line_of(old), after_start=_line_of(new), lines=lines)
        blocks.setdefault(path, []).append((_line_of(shown), hunk, mine))
    files = []
    for path in sorted(blocks)[:MOST_FILES]:
        found = sorted(blocks[path], key=lambda b: b[0])
        known = [s.usd for _, _, mine in found for s in mine if s.usd is not None]
        kinds = sides[path]
        files.append(
            CodeFile(
                path=path,
                status="added"
                if kinds == {"added"}
                else "removed"
                if kinds == {"removed"}
                else "changed",
                hunks=[h for _, h, _ in found],
                usd=sum(known, Decimal(0)) if known else None,
            )
        )
    return ChangeCode(source="settings", files=files)
