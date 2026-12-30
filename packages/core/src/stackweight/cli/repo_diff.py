"""``stackweight diff``, ``show`` and ``blame``: what changed, why, who did it and what it cost."""

from __future__ import annotations

import difflib
import json
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final

import typer

from stackweight.cli.progress_line import Quiet
from stackweight.cli.repo_basics import (
    FOLLOWS,
    Folder,
    Json,
    answering,
    delta,
    framework,
    moved,
    page,
    table,
    users,
    when,
)
from stackweight.cli.repo_common import connect, opened, short_step, snapshots_of
from stackweight.cli.repo_text import holds_words
from stackweight.history.definition_diff import yaml_changes
from stackweight.history.figures import Figures
from stackweight.history.markdown import biggest, change_markdown, smaller
from stackweight.history.matching import match_stacks
from stackweight.history.model import Change, Step
from stackweight.history.scaling import scaling_sentence
from stackweight.history.words import join, labels_of, money, shown, value_text
from stackweight.load.rename import definition_data
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.repo.comparing import Compared, compare, compare_sides, load_version
from stackweight.repo.errors import RefNotFound, RepoError
from stackweight.repo.graph import line, resolve, title
from stackweight.repo.pricing import LocalPricer, Side, compiled
from stackweight.repo.reading import Flags, read_system
from stackweight.repo.remote import Remote
from stackweight.repo.store import Commit
from stackweight.repo.work import Session

__all__ = ["blame_cmd", "change_lines", "diff_cmd", "show_cmd"]

Prices = Annotated[
    list[Path] | None,
    typer.Option(
        "--prices",
        help="Price snapshot file, one per provider. Without any, the ones the project has or "
        "its server are used.",
        metavar="FILE",
        exists=True,
        dir_okay=False,
    ),
]
_SIGNS: Final = {"add": "+", "remove": "-", "follow": FOLLOWS}
_MOST_STEPS: Final = 20
_MOST_SCALING: Final = 3


# -- showing a comparison ----------------------------------------------------------------------


def _head(change: Change) -> list[str]:
    """Return the first line: which deployments changed, came or went."""
    said, same = [], []
    edited = {r.deployment for r in change.resources if r.status != "follows"}
    for d in change.deployments:
        if d.status == "same":
            same.append(d.name)
        elif d.status != "changed":
            said.append(f"{d.name}: {d.status}")
        elif d.framework_before != d.framework_after and d.framework_before and d.framework_after:
            said.append(
                f"{d.name}: {framework(d.framework_before)} to {framework(d.framework_after)}"
            )
        elif d.name in edited:
            said.append(f"{d.name}: changed")
        else:
            same.append(d.name)  # only what it costs moved, which the steps tell
    if same:
        said.append(f"{', '.join(same)}: same")
    return [f"{'. '.join(said)}"] if said and len(change.deployments) > 1 else []


def _what(step: Step) -> str:
    many = step.count > 1 and not step.label.startswith(str(step.count))
    return f"{step.label} and {step.count - 1} more" if many else step.label


def _why(step: Step, steps: Sequence[Step]) -> str:
    if step.kind == "follow" and step.caused_by is not None:
        cause = next((s for s in steps if s.id == step.caused_by), None)
        if cause is not None:
            word = {"add": "is new", "remove": "is gone"}.get(cause.kind, "changed")
            return f"because {_what(cause)} {word}. {step.why}"
    return step.why


def _steps(change: Change, priced: bool) -> list[str]:
    big, rest = biggest(change.steps, _MOST_STEPS)
    rows = []
    for step in change.steps:
        if step not in big:
            continue
        cost = "" if not priced else "?" if step.usd is None else delta(round(step.usd, 2))
        rows.append((f"{_SIGNS.get(step.kind, '~')} {_what(step)}", cost, _why(step, change.steps)))
    if rest:
        small = sum((s.usd for s in rest if s.usd is not None), Decimal(0))
        rows.append((f"~ {smaller(len(rest))}", delta(round(small, 2)) if priced else "", ""))
    if not priced:
        rows = [(what, "", why) for what, _, why in rows]
        return [text.rstrip() for text in table([(w, y) for w, _, y in rows])]
    return table(rows, right=frozenset({1}))


def _figures(change: Change, priced: bool) -> list[str]:
    lines = []
    before, after = change.before.total_usd, change.after.total_usd
    if priced:
        if before == after:
            lines.append(f"  Price   {money(after)} in both")
        else:
            lines.append(f"  Price   {money(before)} to {money(after)}    {moved(before, after)}")
    for scene in change.scenes[:1]:
        a, b = scene.before.holds_users, scene.after.holds_users
        if a is None and b is None:
            continue
        both = users(a) == users(b)
        lines.append(f"  Holds   {f'{users(b)} users in both' if both else holds_words(a, b)}")
    lines += [f"  Scales  {scaling_sentence(c)}" for c in change.scaling[:_MOST_SCALING]]
    return lines


def change_lines(found: Compared, *, stat: bool = False) -> list[str]:
    """Return a comparison as lines for a terminal."""
    change, priced = found
    head = _head(change)
    if stat:
        rows = [
            (
                d.name,
                d.status,
                f"{money(d.before_usd)} to {money(d.after_usd)}"
                if priced and d.before_usd is not None and d.after_usd is not None
                else money(d.after_usd if d.after_usd is not None else d.before_usd)
                if priced
                else "",
            )
            for d in change.deployments
        ]
        counts = Counter(str(r.status) for r in change.resources)
        text = "  " + ", ".join(f"{counts[s]} {s}" for s in ("added", "changed", "removed"))
        return [*table(rows), text, "", *_figures(change, priced)]
    steps = _steps(change, priced)
    body = steps or ["  Nothing that costs or holds anything changed."]
    figures = _figures(change, priced)
    return [*head, *([""] if head else []), *body, *([""] if figures else []), *figures]


# -- diff --------------------------------------------------------------------------------------


def _folder_side(session: Session) -> Side:
    """Return the system the working folder holds now."""
    tip = session.tip
    before = session.stack(tip) if tip is not None else None
    options = Flags(paths=session.project.paths)
    reading = read_system(
        session.repo,
        session.project,
        options,
        before=before,
        before_name=title(session.refs, tip.id) if tip is not None else "",
    )
    if reading.failures:
        first = reading.failures[0]
        msg = f"{first.name or 'a file'} can't be read: {first.where}: {first.message}"
        raise RepoError(msg, hint="Fix it, or compare two scans.")
    if reading.stack is None:
        msg = f"no infrastructure code found in {session.repo.root}"
        raise RepoError(msg)
    return Side(reading.stack, session.repo.load_yaml(session.project))


def _split(first: str | None, second: str | None) -> tuple[str, str | None]:
    if first is not None and second is None and ".." in first:
        left, _, right = first.replace("...", "..").partition("..")
        return left or "HEAD", right or "HEAD"
    return first or "HEAD", second


def _load_diff(
    session: Session, first: str, second: str, snapshots: Sequence[Path], remote: Remote | None
) -> Compared:
    """Compare two versions of the load on the newest system."""
    tip = session.tip
    if tip is None:
        msg = f"{session.refs.head} has no scan yet"
        raise RefNotFound(msg)
    stack = session.stack(tip)
    objects = [load_version(session, t)[0] for t in (first, second)]
    sides = [Side(stack, session.store.get(o).decode("utf-8")) for o in objects]
    if not snapshots and remote is not None:
        figures = [remote.preview(side, session.refs.head, None).after for side in sides]
        return Compared(_with_figures(LocalPricer(()).change(*sides), *figures), True)
    return compare_sides(sides[0], sides[1], snapshots)


def _with_figures(change: Change, before: Figures, after: Figures) -> Change:
    """Return a comparison made without prices, with the server's totals and users in it."""
    scenes = [
        s.model_copy(
            update={
                "before": s.before.model_copy(update={"holds_users": before.holds_users}),
                "after": s.after.model_copy(update={"holds_users": after.holds_users}),
            }
        )
        for s in change.scenes[:1]
    ]
    return change.model_copy(
        update={
            "before": change.before.model_copy(update={"total_usd": before.total_usd}),
            "after": change.after.model_copy(update={"total_usd": after.total_usd}),
            "scenes": scenes,
        }
    )


def _load_lines(first: str, second: str, texts: Sequence[str]) -> list[str]:
    """Return the lines of the load definition that differ, a changed value on one line."""
    one, two = (definition_data(c) if (c := compiled(t)) is not None else {} for t in texts)
    rows = [
        (f"~ {k.name}", f"{shown(k.before)} to {shown(k.after)}")
        if k.before is not None and k.after is not None
        else (f"+ {k.name}", shown(k.after))
        if k.before is None
        else (f"- {k.name}", shown(k.before))
        for k in yaml_changes(one, two)
    ]
    return table(rows) or [f"  {first} and {second} say the same."]


def diff_cmd(
    first: Annotated[
        str | None,
        typer.Argument(
            help="A scan (21, #21, a short id), branch, tag or load version (load@3). The newest "
            "scan when left out. main..cdk names both sides.",
            show_default=False,
        ),
    ] = None,
    second: Annotated[
        str | None,
        typer.Argument(help="The other side; the files here when left out.", show_default=False),
    ] = None,
    stat: Annotated[
        bool, typer.Option("--stat", help="Only the deployments and how many resources changed.")
    ] = False,
    markdown: Annotated[
        bool, typer.Option("--markdown", help="Print it as Markdown, for a comment.")
    ] = False,
    prices: Prices = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Don't ask the server for anything.")
    ] = False,
    as_json: Json = False,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Show what differs between two scans, branches or load versions, and why the price moved."""
    with answering():
        session = opened(folder)
        snapshots = snapshots_of(session, prices or ())
        remote = None if offline or snapshots else connect(session.project, needed=False)
        a, b = _split(first, second)
        tell = short_step(quiet)
        tell("Working out what changed and why")
        try:
            if a.startswith("load@") and b is not None and b.startswith("load@"):
                found = _load_diff(session, a, b, snapshots, remote)
                texts = [session.store.get(load_version(session, t)[0]).decode() for t in (a, b)]
                lines = _load_lines(a, b, texts) + _figures(found.change, found.priced)
            else:
                found = _diff(session, a, b, snapshots, remote)
                lines = change_lines(found, stat=stat)
        finally:
            tell("")
    if as_json:
        typer.echo(found.change.model_dump_json(indent=2))
    elif markdown:
        typer.echo(change_markdown(found.change, title=f"{a} to {b or 'the files here'}"), nl=False)
    else:
        page(lines)


def _diff(
    session: Session, a: str, b: str | None, snapshots: Sequence[Path], remote: Remote | None
) -> Compared:
    store, refs = session.store, session.refs
    before = store.commit(resolve(refs, store, a))
    if b is not None:
        after = store.commit(resolve(refs, store, b))
        return compare(session, before, after, snapshots=snapshots, remote=remote)
    side = _folder_side(session)
    note = refs.notes.get(before.id)
    if not snapshots and remote is not None and note is not None and note.scan_id is not None:
        change = remote.preview(side, refs.head, note.scan_id, change=True).change
        if change is not None:
            return Compared(change, priced=True)
    return compare_sides(session.side(before), side, snapshots)


# -- show --------------------------------------------------------------------------------------


def show_cmd(
    which: Annotated[str, typer.Argument(help="A scan, branch or tag.")] = "HEAD",
    prices: Prices = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Don't ask the server for anything.")
    ] = False,
    as_json: Json = False,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Show one scan: who made it and when, its deployments, and what it changed."""
    with answering():
        session = opened(folder)
        store, refs = session.store, session.refs
        commit = store.commit(resolve(refs, store, which))
        snapshots = snapshots_of(session, prices or ())
        remote = None if offline or snapshots else connect(session.project, needed=False)
        found = None
        if commit.parents:
            tell = short_step(quiet)
            tell("Working out what changed and why")
            try:
                parent = store.commit(commit.parents[0])
                found = compare(session, parent, commit, snapshots=snapshots, remote=remote)
            finally:
                tell("")
        if as_json:
            typer.echo(json.dumps(_scan_json(session, commit, found), indent=2, ensure_ascii=False))
            return
        page(_scan_lines(session, commit, found))


def _scan_json(session: Session, commit: Commit, found: Compared | None) -> dict[str, Any]:
    note = session.refs.notes.get(commit.id)
    return {
        "id": commit.id,
        "number": note.number if note is not None else None,
        "message": commit.message,
        "author": commit.author,
        "at": commit.at,
        "parents": [title(session.refs, p) for p in commit.parents],
        "web_url": note.web_url if note is not None else None,
        "deployments": [
            {"name": p.name, "framework": p.framework, "root": p.root, "resources": p.resources}
            for p in commit.parts
        ],
        "change": found.change.model_dump(mode="json") if found is not None else None,
    }


def _scan_lines(session: Session, commit: Commit, found: Compared | None) -> list[str]:
    refs = session.refs
    note = refs.notes.get(commit.id)
    follows = f", after {join(title(refs, p) for p in commit.parents)}" if commit.parents else ""
    lines = [
        f"{title(refs, commit.id)}  {commit.message}",
        f"{commit.author}, {when(commit.at)}{follows}",
        *([note.web_url] if note is not None and note.web_url else []),
        "",
        *table(
            [
                (
                    p.name,
                    framework(p.framework),
                    p.root,
                    str(p.resources),
                    f"kept from {p.kept_from}" if p.kept_from else "",
                )
                for p in commit.parts
            ],
            right=frozenset({3}),
        ),
        "",
    ]
    if found is None:
        total = Decimal(note.total_usd) if note is not None and note.total_usd else None
        return [*lines, f"  Price   {money(total)} a month"] if total is not None else lines[:-1]
    return [*lines, *change_lines(found)]


# -- blame -------------------------------------------------------------------------------------


def _find(stack: ParsedStack, text: str) -> Resource:
    """Return the resource an address or a short name means."""
    managed = [r for r in stack.resources if r.mode == "managed"]
    exact = [r for r in managed if r.address == text]
    if exact:
        return exact[0]
    labels = labels_of(managed)
    near = [r for r in managed if labels[r.address] == text] or [
        r for r in managed if r.address.endswith((f":{text}", f".{text}"))
    ]
    if len(near) == 1:
        return near[0]
    if near:
        listed = ", ".join(r.address for r in near[:5])
        msg = f"{text} could be {listed}"
        raise RefNotFound(msg, hint="Give the whole address.")
    msg = f"there is no resource {text} in the newest scan"
    close = difflib.get_close_matches(text, [r.address for r in managed], n=3, cutoff=0.5)
    hint = f"There are: {', '.join(close)}." if close else "Give its address or its short name."
    raise RefNotFound(msg, hint=hint)


def _life(session: Session, start: Commit, address: str) -> list[tuple[Commit, Resource | None]]:
    """Return the resource in each version of the branch, the newest first, up to its first.

    It is followed through other names, modules and frameworks.
    """
    out: list[tuple[Commit, Resource | None]] = []
    after: ParsedStack | None = None
    later: Resource | None = None
    for commit in line(session.store, start.id):
        stack = session.stack(commit)
        found = next((r for r in stack.resources if r.address == address), None)
        if (
            after is not None
            and later is not None
            and (found is None or found.deployment != later.deployment)
        ):
            names = {b: a for a, b in match_stacks(stack, after).pairs.items()}
            address = names.get(later.address, "")
            found = next((r for r in stack.resources if r.address == address), None)
        out.append((commit, found))
        if found is None:
            break
        after, later = stack, found
    return out


def _last_changes(life: list[tuple[Commit, Resource | None]]) -> dict[str, Commit]:
    """Return the version that set each attribute to what it is now."""
    newest = life[0][1]
    if newest is None:
        return {}
    out: dict[str, Commit] = {}
    for name in newest.attributes:
        now = value_text(newest.attributes.get(name))
        setter = life[0][0]
        for commit, resource in life:
            if resource is None or value_text(resource.attributes.get(name)) != now:
                break
            setter = commit
        out[name] = setter
    return out


def _costs(
    session: Session,
    life: list[tuple[Commit, Resource | None]],
    wanted: set[str],
    address: str,
    snapshots: Sequence[Path],
    remote: Remote | None,
) -> dict[str, tuple[Decimal | None, Decimal | None]]:
    """Return what the resource cost before and at each version that changed it."""
    order = [c for c, r in life if r is not None]
    addresses = {c.id: r.address for c, r in life if r is not None}
    found: dict[str, Decimal | None] = {}
    if snapshots:
        pricer = LocalPricer(snapshots)
        for i, commit in enumerate(order):
            if commit.id in wanted or (i and order[i - 1].id in wanted):
                found[commit.id] = pricer.cost(session.side(commit), addresses[commit.id])
    elif remote is not None:
        by_scan = {v.scan_id: v.usd for v in remote.resource_history(address, session.refs.head)}
        for commit in order:
            note = session.refs.notes.get(commit.id)
            if note is not None and note.scan_id in by_scan:
                found[commit.id] = by_scan[note.scan_id]
    out: dict[str, tuple[Decimal | None, Decimal | None]] = {}
    last: Decimal | None = None
    for commit in reversed(order):
        now = found.get(commit.id, last)
        out[commit.id] = last, now
        last = now
    return out


def _cost_text(costs: tuple[Decimal | None, Decimal | None] | None) -> str:
    if costs is None or costs[1] is None:
        return ""
    before, after = costs
    if before is None:
        return f"{money(after)} a month"
    if before == after:
        return "no change"
    return f"{money(before)} to {money(after)}"


def blame_cmd(
    address: Annotated[
        str, typer.Argument(help="A resource: its address, or the short name scan and diff use.")
    ],
    which: Annotated[str, typer.Argument(help="The scan or branch to look at.")] = "HEAD",
    prices: Prices = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Don't ask the server for anything.")
    ] = False,
    as_json: Json = False,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Show who last changed each setting of a resource, in which scan, and what it cost."""
    with answering():
        session = opened(folder)
        store, refs = session.store, session.refs
        start = store.commit(resolve(refs, store, which))
        resource = _find(session.stack(start), address)
        tell = short_step(quiet)
        tell("Looking through the scans")
        try:
            life = _life(session, start, resource.address)
            setters = _last_changes(life)
            snapshots = snapshots_of(session, prices or ())
            remote = None if offline or snapshots else connect(session.project, needed=False)
            wanted = {c.id for c in setters.values()}
            costs = _costs(session, life, wanted, resource.address, snapshots, remote)
        finally:
            tell("")
    rows = sorted(setters.items(), key=lambda s: (s[1].at, s[0]), reverse=True)
    if as_json:
        out = [
            {
                "setting": name,
                "value": value_text(resource.attributes.get(name)),
                "scan": title(refs, commit.id),
                "author": commit.author,
                "at": commit.at,
                "message": commit.message,
                "before_usd": _text(costs.get(commit.id, (None, None))[0]),
                "after_usd": _text(costs.get(commit.id, (None, None))[1]),
            }
            for name, commit in rows
        ]
        typer.echo(json.dumps(out, indent=2, ensure_ascii=False))
        return
    ref = resource.source_ref
    where = f", {ref.file} line {ref.line}" if ref is not None and ref.line else ""
    inside = f" in {resource.deployment}" if resource.deployment else ""
    lines = [f"{resource.address}{inside}{where}", ""]
    lines += table(
        [
            (
                name,
                value_text(resource.attributes.get(name)),
                title(refs, commit.id),
                commit.author,
                when(commit.at),
                _cost_text(costs.get(commit.id)),
            )
            for name, commit in rows
        ]
    )
    page(lines)


def _text(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None
