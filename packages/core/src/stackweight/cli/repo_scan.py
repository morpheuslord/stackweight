"""``stackweight scan`` and ``stackweight push``: reading the whole system, and recording it."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any

import typer

from stackweight.cli.ci import Build, Ci, Comment, Markdown
from stackweight.cli.gate import FailIf
from stackweight.cli.parse_cmd import ClusterSettings, ExtraVars, VarFiles, Vars, parse_options
from stackweight.cli.progress_line import Quiet
from stackweight.cli.repo_basics import (
    Folder,
    Json,
    answering,
    fail,
    framework,
    interactive,
    price_line,
    say,
    table,
)
from stackweight.cli.repo_common import connect, short_step, snapshots_of, started
from stackweight.cli.repo_text import (
    cloud_of,
    crossing_lines,
    deployments,
    holds,
    holds_line,
    link_lines,
    overlap_lines,
    place,
    price_words,
    unpriced_words,
)
from stackweight.cli.signin import default_server
from stackweight.cli.stack_inputs import warn_about_values
from stackweight.cli.tag_rules import RequireTag, untagged_json
from stackweight.environments.words import unused_words
from stackweight.history.system import suggest_copies
from stackweight.history.words import count_word, join
from stackweight.parsers.base import ParseOptions
from stackweight.repo.errors import EXIT_FAILED, RepoError
from stackweight.repo.graph import title
from stackweight.repo.look import Look, as_json, examine, lost_names, missing, nothing_here
from stackweight.repo.project import DeploymentEntry, slug
from stackweight.repo.reading import Failure, Flags, settings_for
from stackweight.repo.remote import Offline as Away
from stackweight.repo.remote import Refused, Remote, in_ci
from stackweight.repo.saving import (
    Saved,
    Wanted,
    check_code,
    check_latest,
    first_branch,
    remember,
    save_look,
)
from stackweight.repo.store import Refs
from stackweight.repo.sync import DEPTH, fetch, pull, send_waiting
from stackweight.repo.work import Session, parts_of

__all__ = ["project_options", "push_cmd", "scan_cmd"]

Prices = Annotated[
    list[Path] | None,
    typer.Option(
        "--prices",
        help="Price snapshot file, one per provider, to work out costs here. Remembered. "
        "Without any, the project's server does it.",
        metavar="FILE",
        exists=True,
        dir_okay=False,
    ),
]
With = Annotated[
    list[str] | None,
    typer.Option(
        "--with",
        help="A deployment kept somewhere else, with its name in front: feed=../k8s/feed. "
        "Remembered. Repeat for more.",
        metavar="NAME=PATH",
    ),
]
WorkspaceName = Annotated[
    str | None,
    typer.Option("--workspace", help="Value of terraform.workspace. Remembered."),
]
Environments = Annotated[
    list[str] | None,
    typer.Option(
        "--env",
        help="Read the code for this environment, such as prod: its value files in every "
        "framework. With a deployment in front (feed=staging) for that one alone. Remembered.",
        metavar="[DEPLOYMENT=]NAME",
    ),
]
Offline = Annotated[bool, typer.Option("--offline", help="Don't ask the server for anything.")]


# -- what the flags mean -----------------------------------------------------------------------


def _with(session: Session, texts: Sequence[str]) -> None:
    project = session.project
    for text in texts:
        name, mark, given = text.partition("=")
        if not mark or not name or not given:
            msg = f"--with {text}: give a name and a folder, such as feed=../k8s/feed"
            raise RepoError(msg)
        path = Path(given).expanduser()
        if not path.exists():
            raise RepoError(f"--with {text}: there is no {given}")
        root = session.repo.shown(path)
        entry = project.entry(name)
        if entry is None:
            project.deployments.append(DeploymentEntry(name, root))
        else:
            entry.root = root


def _paths(session: Session, given: Sequence[Path]) -> None:
    """Take the folders a scan is about: those in the project, and others as deployments."""
    if not given:
        return
    inside = []
    for path in given:
        root = session.repo.shown(path)
        if session.repo.is_inside(root):
            inside.append(root)
        else:
            _with(session, [f"{path.resolve().name}={path}"])
    session.project.paths = [] if "." in inside else inside


def _clusters(session: Session, look: Look, texts: Sequence[str]) -> None:
    """Remember what Kubernetes deployments run on, by deployment."""
    found = [d for d in look.stack.deployments if d.framework == "kubernetes"]
    for text in texts:
        head, _, _ = text.partition("=")
        root, mark, settings = text.partition(":") if ":" in head else ("", "", text)
        for d in found:
            if mark and root not in (d.root, d.name):
                continue
            entry = session.project.entry(d.name)
            if entry is None:
                entry = DeploymentEntry(d.name, d.root, d.framework)
                session.project.deployments.append(entry)
            entry.runs_on = settings


def _snapshots(session: Session, given: Sequence[Path]) -> list[Path]:
    if given:
        session.project.prices = [session.repo.shown(p) for p in given]
    return snapshots_of(session)


def _pick(session: Session, text: str) -> None:
    """Remember an environment: the project's, or with ``feed=staging`` one deployment's."""
    project = session.project
    name, mark, environment = text.rpartition("=")
    if not mark:
        project.environment = text.strip() or None
        return
    entry = project.entry(name) or next((e for e in project.deployments if e.root == name), None)
    if entry is None:
        tip = session.tip
        known = {p.name: p.root for p in tip.parts} if tip is not None else {}
        if name not in known and not (session.repo.root / name).exists():
            listed = join([*known, *(e.name for e in project.deployments)]) or "none yet"
            msg = f"--env {text}: there is no deployment or folder {name} (there are: {listed})"
            raise RepoError(msg)
        root = known.get(name, name)
        entry = DeploymentEntry(name if name in known else slug(name), root)
        project.deployments.append(entry)
    entry.environment = environment.strip() or None


def project_options(
    session: Session,
    var_file: list[str] | None,
    var: list[str] | None,
    workspace: str | None,
    extra_var: list[str] | None,
    cluster: list[str] | None,
    env: list[str] | None = None,
) -> ParseOptions:
    """Return how to read a project: what the flags say, and what earlier ones said for the rest."""
    project = session.project
    for text in env or ():
        _pick(session, text)
    if workspace is not None:
        project.workspace = workspace
    if var_file:
        found = parse_options(var_file, None, "default", None).var_files
        project.var_files = [
            session.repo.shown(p) if p.is_absolute() else p.as_posix() for p in found
        ]
    files = [
        str(session.repo.root / f) if (session.repo.root / f).is_file() else f
        for f in project.var_files
    ]
    workspace = project.workspace or "default"
    return parse_options(files, var, workspace, extra_var, cluster, project.environment)


def _keep(session: Session) -> None:
    """Write what the flags changed, without what only the environment says."""
    disk = session.repo.project()
    kept = ("deployments", "elsewhere", "environment", "paths", "prices", "var_files", "workspace")
    for name in kept:
        setattr(disk, name, getattr(session.project, name))
    session.repo.save_project(disk)


# -- scan --------------------------------------------------------------------------------------


def _status(look: Look, name: str) -> str:
    if name in look.reading.failed:
        return "can't be read"
    text = look.deltas[name].text
    if name in look.session.project.elsewhere:
        return "in another folder"
    entry = next(d for d in look.stack.deployments if d.name == name)
    if entry.role == "copy":
        return f"{text}, a copy{f' of {entry.copy_of}' if entry.copy_of else ''}"
    return f"{text}, kept from {entry.kept_from}" if entry.kept_from else text


def _system(look: Look) -> list[str]:
    """Return the deployments and how they fit together."""
    stack = look.stack
    sizes = {p.name: p.resources for p in parts_of(stack)}
    count = len(stack.deployments)
    head = f"{look.session.project.name}, {deployments(count)} read"
    rows = [
        (
            d.name,
            framework(d.framework),
            cloud_of(d),
            place(d.root, [o.root for o in stack.deployments]),
            str(sizes[d.name]),
            _status(look, d.name),
        )
        for d in stack.deployments
    ]
    lines = [f"{head} together" if count > 1 else head, *table(rows, right=frozenset({4}))]
    lines += [f"  {name} is gone" for name in look.reading.gone]
    facts = [("Linked", text) for text in link_lines(stack)]
    if look.after is not None:
        facts += [("Clouds", text) for text in crossing_lines(look.after.crossings)]
    facts += [("Overlap", text) for text in overlap_lines(stack)]
    if facts:
        lines += ["", *(f"  {label:<7}  {text}" for label, text in facts)]
    return lines


def _money(look: Look) -> list[str]:
    """Return what the change does to the price and to what the system holds."""
    after, before = look.after, look.before
    if after is None:
        return []
    lines = []
    if look.priced and (before is None or before.total_usd != after.total_usd):
        lines.append(price_line(before.total_usd if before else None, after.total_usd))
    held = holds(before, after)
    if held is not None and not held.endswith("same as before"):
        lines.append(f"  Holds   {held}")
    return lines


def _failed(failures: Sequence[Failure]) -> list[str]:
    rows = [(f.name or "-", f"{f.where}: {f.message}") for f in failures]
    return [f"  {typer.style('no', fg=typer.colors.RED)}   {line.strip()}" for line in table(rows)]


def _switch_lines(look: Look) -> list[str]:
    """Return what to do when a deployment changed its framework on the first branch."""
    refs = look.session.refs
    lines = []
    for switch in look.reading.switches:
        text = f"{switch.name} was {framework(switch.before)} and is {framework(switch.after)} now."
        lines.append(typer.style(text, fg=typer.colors.YELLOW))
    lines[-1] += " Nothing was saved."
    name: str = look.reading.switches[0].after
    taken = refs.branches.keys() | refs.server.keys()
    if name in taken:
        name = next(n for i in range(2, 1000) if (n := f"{name}-{i}") not in taken)
    return [*lines, f"Put it on a branch:   stackweight branch {name}"]


def _needs_branch(look: Look) -> bool:
    """Whether a deployment changed its framework on the branch everybody shares."""
    refs = look.session.refs
    return bool(look.reading.switches) and refs.head == first_branch(refs)


def _shortened(asks: list[str]) -> str:
    """Join the first few; a system without any load has a long list."""
    return join(asks if len(asks) < 5 else [*asks[:3], f"{len(asks) - 3} more"])


def _next(look: Look) -> str:
    tip = look.session.tip
    same = look.same and tip is not None
    head = (
        f"Nothing changed since {title(look.session.refs, tip.id)}."
        if same and tip is not None
        else "Nothing is saved yet."
    )
    asks = missing(look)
    if asks:
        text = f"{count_word(len(asks), 'thing')} to fill in:"
        styled = typer.style(text, fg=typer.colors.YELLOW)
        return f"{head} {styled} {_shortened(asks)}.   Next: stackweight define"
    return head if same else f"{head}   Next: stackweight push"


def _look_like_copies(look: Look) -> list[str]:
    """Point out what looks like a test copy; only a person can say that it is one."""
    settings = settings_for(look.session.project, {})
    return [
        f"{s.name} looks like a test or staging copy, and counts as part of the live system. "
        f"If it is one: stackweight define --copy {s.name}"
        for s in suggest_copies(look.stack, settings)
    ]


def _look(
    session: Session,
    flags: Flags,
    *,
    prices: Sequence[Path],
    quiet: bool,
    remote: Remote | None,
) -> Look:
    snapshots = _snapshots(session, prices)
    tell = short_step(quiet)
    try:
        look = examine(session, flags, snapshots=snapshots, remote=remote, tell=tell)
    finally:
        tell("")
    if look.stack is not None:
        warn_about_values(look.stack)
    return look


def scan_cmd(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Folders the system is in, when it isn't the whole project. Remembered; "
            "'.' is everything again.",
            exists=True,
            show_default=False,
        ),
    ] = None,
    also: With = None,
    prices: Prices = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: WorkspaceName = None,
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: Environments = None,
    offline: Offline = False,
    ci: Ci = False,
    fail_if: FailIf = None,
    require_tag: RequireTag = None,
    markdown: Markdown = None,
    comment: Comment = False,
    as_json_: Json = False,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Read the base and every other deployment together, and show what changed.

    Nothing is recorded. The framework and the cloud of each deployment are found by
    themselves. The project is the folder with .stackweight in it, here or above; the first
    scan makes one here.
    """
    with answering():
        build = Build.of(fail_if, markdown, require_tag=require_tag, comment=comment)
        as_json_, quiet = as_json_ or ci, quiet or ci
        session, new = started(folder)
        _with(session, also or ())
        _paths(session, paths or ())
        options = project_options(session, var_file, var, workspace, extra_var, cluster, env)
        flags = Flags(options, session.project.paths)
        remote = None if offline else connect(session.project, needed=False)
        if remote is not None:
            _catch_up(session, remote, quiet)
        build.before(session, remote)
        look = _look(session, flags, prices=prices or (), quiet=quiet, remote=remote)
        if look.reading.stack is not None:
            _clusters(session, look, cluster or ())
        _keep(session)
        tip = session.tip
        remember(look, tip.id if tip is not None and look.same else None)
        build.write(look, snapshots_of(session), remote)
        if as_json_:
            _print_json(look, build)
        else:
            _show_scan(look, new)
    if look.reading.failures:
        raise typer.Exit(code=EXIT_FAILED)
    build.end(look)


def _print_json(look: Look, build: Build, **more: object) -> None:
    data = as_json(look) | {"limits_passed": build.passed(look)}
    data |= {"tags_to_fix": untagged_json(build.untagged(look))} | more
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False))


def _show_scan(look: Look, new: bool) -> None:
    if new:
        name = look.session.project.name
        typer.echo(f"New project {name}, kept in {look.session.repo.folder}", err=True)
    if look.reading.failures and look.reading.stack is None:
        for line in _failed(look.reading.failures):
            say(line)
        return
    if _needs_branch(look) and not look.reading.failures:
        for line in _switch_lines(look):
            say(line)
        return
    for line in _system(look):
        say(line)
    say()
    if look.reading.failures:
        for line in _failed(look.reading.failures):
            say(line)
        say()
        say("Nothing is saved yet. Fix it and scan again.")
        return
    lines = _money(look)
    if lines:
        for line in lines:
            say(line)
        say()
    if look.after is not None and look.after.left_out:
        for x in look.after.left_out:
            say(typer.style(x.said, fg=typer.colors.YELLOW))
        say()
    if look.note is not None:
        say(look.note)
    lost = lost_names(look)
    if lost:
        say(f"{_lost_words(look, lost)}.")
    for line in unused_words(look.stack):
        say(line)
    for line in _look_like_copies(look):
        say(line)
    say(_next(look))


# -- push --------------------------------------------------------------------------------------


def _checks(look: Look) -> tuple[list[str], list[str]]:
    """Return what is right about the system, and what a person should know."""
    stack, after = look.stack, look.after
    counted = len(stack.overlaps)
    twice = (
        "nothing counted twice"
        if not counted
        else f"{count_word(counted, 'thing')} declared twice and counted once"
    )
    count = len(stack.deployments)
    good = [f"{deployments(count)}, {count_word(look.resources, 'resource')}, {twice}"]
    odd: list[str] = []
    if after is not None and look.priced:
        have, lack = price_words(after)
        good += [have] if have else []
        odd += [lack] if lack else []
        if not lack:
            odd += unpriced_words(after)
        odd += [x.said for x in after.left_out]
    elif look.note is not None:
        odd.append(look.note[0].lower() + look.note[1:].removesuffix("."))
    if look.load_yaml is None:
        odd.append("there is no load, so nobody can say how many users it holds")
    elif after is not None:
        lost = lost_names(look)
        if lost:
            odd.append(_lost_words(look, lost))
        idle = [d.name for d in after.deployments if not d.loaded]
        if idle:
            odd.append(f"no load reaches {join(idle)}")
        else:
            good.append("load reaches every deployment" if count > 1 else "load reaches it")
    return good, odd


def _lost_words(look: Look, names: Mapping[str, str | None]) -> str:
    where = look.session.repo.shown(look.session.repo.load_path(look.session.project))
    moved = [(old, new) for old, new in names.items() if new is not None and new != old]
    if moved:
        old, new = moved[0]
        more = f", and {len(names) - 1} more like it" if len(names) > 1 else ""
        return f"{where} names {old}, which is {new} now{more}"
    verb = "is" if len(names) == 1 else "are"
    return f"{where} names {_shortened(list(names))}, which {verb} not in the code"


def _ask(look: Look) -> tuple[bool, str | None]:
    """Ask where a version goes. Returns whether it is a new history, and its branch."""
    refs, stack = look.session.refs, look.stack
    tip = look.session.tip
    count = len(stack.deployments)
    after = f"after {title(refs, tip.id)}" if tip is not None else ""
    say(f"Save all {count} as" if count > 1 else "Save it as")
    say(f"  1  the next commit on {refs.head}, {after}")
    say("  2  a new scan, with a history of its own")
    while True:
        answer = str(
            typer.prompt("[1]", default="1", show_default=False, prompt_suffix=" ")
        ).strip()
        if answer == "1":
            return False, None
        if answer == "2":
            free = next(n for i in range(2, 1000) if (n := f"history-{i}") not in refs.branches)
            name = str(typer.prompt("What is the new history called?", default=free)).strip()
            return True, name
        say("Answer 1 or 2.")


def _message(given: str | None, look: Look) -> str:
    """Return the message of a push; without one, what changed in a few words."""
    if given is not None and given.strip():
        return given.strip()
    if look.session.tip is None:
        return "First scan"
    moved = [f"{n}: {d.text}" for n, d in look.deltas.items() if d]
    moved += [f"{n}: removed" for n in look.reading.gone]
    if moved:
        return "; ".join(moved)[:200]
    return "Change the load"


def _refuse(look: Look) -> typer.Exit:
    """Say which deployment could not be read, and what to do about it."""
    reading = look.reading
    names = [d.name for d in reading.stack.deployments] if reading.stack is not None else []
    fine = [n for n in names if n not in reading.failed]
    if fine:
        say(f"  {typer.style('ok', fg=typer.colors.GREEN)}   {', '.join(fine)}")
    for line in _failed(reading.failures):
        say(line)
    say()
    total = len(set(names) | set(reading.failed))
    broken = len(reading.failed) or 1
    if total > 1:
        verb = f"{broken} of the {total}"
        say(f"Nothing was saved, because {_one(verb)} couldn't be read.")
    else:
        say("Nothing was saved, because it couldn't be read.")
    tip = look.session.tip
    known = {p.name for p in tip.parts} if tip is not None else set()
    keep = [n for n in reading.failed if n in known]
    if keep and len(keep) == len(reading.failed) and all(f.name for f in reading.failures):
        say(f"Fix it and push again, or keep the last good version of {join(keep)}:")
        flags = " ".join(f"--keep {n}" for n in keep)
        say(f"  stackweight push {flags}")
    else:
        say("Fix it and push again.")
    return typer.Exit(code=EXIT_FAILED)


def _one(text: str) -> str:
    return text.replace("1 of", "one of", 1) if text.startswith("1 of") else text


def saved_line(saved: Saved, refs: Refs, branch: str) -> str:
    """Return ``Sent as #21 on main.``, or where the version waits."""
    if saved.sent is not None:
        scan = "" if branch == first_branch(refs) else "scan "
        return f"Sent as {scan}#{saved.sent.number} on {branch}."
    name = title(refs, saved.commit.id)
    text = f"Saved as {name} on {branch}."
    if saved.waiting == "offline":
        return f"{text} The server can't be reached, so it goes with the next push."
    if saved.waiting == "later":
        return f"{text} It goes to the server with the next push."
    return text


def push_cmd(
    message: Annotated[
        str | None,
        typer.Option("-m", "--message", help="What changed, in your words.", show_default=False),
    ] = None,
    commit: Annotated[
        bool, typer.Option("--commit", help="Save it as the next commit; don't ask.")
    ] = False,
    new_scan: Annotated[
        bool,
        typer.Option("--new-scan", help="Save it as a scan with a history of its own; don't ask."),
    ] = False,
    branch: Annotated[
        str | None,
        typer.Option(
            "--branch", help="The branch it goes on; with --new-scan, the new history's name."
        ),
    ] = None,
    keep: Annotated[
        list[str] | None,
        typer.Option(
            "--keep",
            help="Take this deployment from the last scan, when it can't be read. Repeat for more.",
            metavar="NAME",
        ),
    ] = None,
    with_code: Annotated[
        bool,
        typer.Option(
            "--with-code",
            help="Also send the code files. The project has to allow it. Value files stay here.",
        ),
    ] = False,
    also: With = None,
    prices: Prices = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: WorkspaceName = None,
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: Environments = None,
    offline: Offline = False,
    ci: Ci = False,
    fail_if: FailIf = None,
    require_tag: RequireTag = None,
    markdown: Markdown = None,
    as_json_: Json = False,
    quiet: Quiet = False,
    folder: Folder = Path(),
) -> None:
    """Check every deployment and record them as one scan, here and on the server.

    It is all or nothing: when one of them can't be read, nothing is saved. What is sent are the
    results (resources, settings, links, file names and lines, the load), never the code unless
    --with-code says so. Without a server, the scan is recorded on this machine only.
    """
    with answering():
        if commit and new_scan:
            raise fail("give --commit or --new-scan, not both", code=2)
        build = Build.of(fail_if, markdown, require_tag=require_tag)
        as_json_, quiet = as_json_ or ci, quiet or ci
        session, _ = started(folder)
        if branch is not None and not new_scan and branch != session.refs.head:
            _move(session, branch)
        _with(session, also or ())
        options = project_options(session, var_file, var, workspace, extra_var, cluster, env)
        remote = None if offline else connect(session.project, needed=False)
        if remote is not None:
            _catch_up(session, remote, quiet)
            if not new_scan:
                _check(session, remote)
        build.before(session, remote)
        flags = Flags(options, session.project.paths, tuple(keep or ()))
        look = _look(session, flags, prices=prices or (), quiet=quiet, remote=remote)
        if look.reading.stack is None and not look.reading.failures:
            raise nothing_here(session.repo.root)
        build.write(look, snapshots_of(session), remote)
        if look.reading.failures:
            if as_json_:
                _print_json(look, build, saved=None)
                raise typer.Exit(code=EXIT_FAILED)
            raise _refuse(look)
        if cluster:
            _clusters(session, look, cluster)
        if _needs_branch(look) and not new_scan:
            if as_json_:
                _print_json(look, build, saved=None)
            else:
                for line in _switch_lines(look):
                    say(line)
            raise typer.Exit(code=EXIT_FAILED)
        _keep(session)
        passed, untagged = build.passed(look), build.untagged(look)
        if passed or untagged:
            _before(look, full=False, silent=as_json_)
            if as_json_:
                _print_json(look, build, saved=None)
            else:
                why = "a limit was passed" if passed else "tags are missing or wrong"
                say(f"Nothing was saved, because {why}.")
            build.end(look)
        if look.same and not new_scan:
            _nothing_new(look, remote, as_json_)
            return
        asked = interactive() and not (commit or new_scan or keep or as_json_)
        asked = asked and session.refs.head == first_branch(session.refs)
        _before(look, full=asked and not quiet, silent=as_json_)
        asked = asked and session.tip is not None
        if asked:
            new_scan, name = _ask(look)
            branch = name or branch
        elif new_scan and branch is None:
            raise fail("name the new history with --branch", code=2)
        target = branch if new_scan and branch is not None else session.refs.head
        code = check_code(look) if with_code else None
        for name in code.left_out if code is not None else ():
            typer.echo(f"{name} stays here: a password or key is written in it.", err=True)
        wanted = Wanted(
            message=_message(message, look),
            branch=target,
            new_history=new_scan,
            files=code.files if code is not None else None,
        )
        saved = save_look(look, wanted, remote)
        if saved.waiting == "later" and not offline:
            typer.echo(f"You are not signed in to {session.project.server}.", err=True)
        _after(look, saved, target, keep or (), as_json_)
        if saved.waiting == "alone" and (server := default_server()) and not (offline or as_json_):
            say(f"It is on this machine only. Send it too:   stackweight remote {server}")
        if asked:
            say(typer.style("Skip the question with --commit or --new-scan.", dim=True))


def _check(session: Session, remote: Remote) -> None:
    """Refuse early when somebody else pushed.

    A server that is away, or a key that may only send, is no reason to stop: the server checks
    again when it gets the scan.
    """
    try:
        check_latest(session, remote)
    except Away:
        return
    except Refused as exc:
        if exc.status != _FORBIDDEN:
            raise


def _catch_up(session: Session, remote: Remote, quiet: bool) -> None:
    """Get the scans there are when this machine has none yet: a fresh checkout, or a CI job."""
    refs = session.refs
    if refs.tip is not None or refs.server or refs.sending:
        return
    tell = short_step(quiet)
    tell("Getting the scans there are")
    try:
        with session.store.changing() as changed:
            session.refs = changed
            got = fetch(session.store, changed, remote, depth=1 if in_ci() else DEPTH)
            if changed.head in changed.server:
                pull(session.repo, changed, got, {})
            session.refs = changed
    except Away:
        session.refs = refs
    except Refused as exc:
        session.refs = refs
        if exc.status != _FORBIDDEN:
            raise
    finally:
        tell("")


_FORBIDDEN = 403


def _move(session: Session, branch: str) -> None:
    if branch not in session.refs.branches:
        msg = f"there is no branch {branch} here"
        raise RepoError(msg, hint=f"Start it with stackweight branch {branch}.")
    with session.store.changing() as refs:
        refs.head = branch
        session.refs = refs


def _nothing_new(look: Look, remote: Remote | None, quiet: bool) -> None:
    """Send what still waits, and say that the folder has nothing new."""
    session = look.session
    tip = session.tip
    remember(look, tip.id if tip is not None else None)
    sent = []
    if session.refs.sending and remote is not None:
        with session.store.changing() as refs:
            session.refs = refs
            sent = send_waiting(session.store, refs, remote)
    name = title(session.refs, tip.id) if tip is not None else ""
    if quiet:
        typer.echo(json.dumps(as_json(look) | {"saved": None}, indent=2, ensure_ascii=False))
        return
    for scan in sent:
        say(f"Sent as #{scan.number} on {scan.branch or session.refs.head}.")
    say(f"Nothing changed since {name}.")
    if session.refs.sending:
        count = count_word(len(session.refs.sending), "scan")
        say(f"{count} still to be sent; the server can't be reached or you aren't signed in.")


def _before(look: Look, *, full: bool, silent: bool) -> None:
    """Show the checks, the price and the load before saving."""
    if silent:
        return
    good, odd = _checks(look)
    ok = typer.style("ok", fg=typer.colors.GREEN)
    mark = typer.style("?", fg=typer.colors.YELLOW)
    lines = [f"  {ok}   {text}" for text in good] if full else []
    lines += [f"  {mark}    {text}" for text in odd]
    after, before = look.after, look.before
    figures = []
    if after is not None and full:
        if look.priced:
            figures.append(price_line(before.total_usd if before else None, after.total_usd))
        held = holds_line(before, after)
        figures += [held] if held is not None else []
    else:
        figures = _money(look)
    if full and lines and figures:
        lines.append("")
    for line in [*lines, *figures]:
        say(line)
    if full:
        say()


def _after(look: Look, saved: Saved, branch: str, keep: Sequence[str], as_json_: bool) -> None:
    refs = look.session.refs
    if as_json_:
        note = refs.notes.get(saved.commit.id)
        out: dict[str, Any] = as_json(look)
        out["saved"] = {
            "id": saved.commit.id,
            "number": note.number if note is not None else None,
            "branch": branch,
            "message": saved.commit.message,
            "sent": saved.sent is not None,
            "scan_id": saved.sent.id if saved.sent is not None else None,
            "web_url": saved.sent.web_url if saved.sent is not None else None,
        }
        typer.echo(json.dumps(out, indent=2, ensure_ascii=False))
        return
    for scan in saved.others:
        say(f"Sent as #{scan.number} on {scan.branch or branch}, from before.")
    text = saved_line(saved, refs, branch)
    for name in dict.fromkeys(keep):
        part = saved.commit.part(name)
        if part is not None and part.kept_from:
            text += f" {name} is still from {part.kept_from}, and says so everywhere."
    say(text)
