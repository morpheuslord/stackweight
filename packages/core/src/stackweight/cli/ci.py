"""``scan`` and ``push`` in a build: limits, and what changed as Markdown for a comment."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final, NamedTuple

import typer

from stackweight.cli.gate import Figures, Gate, broken, end_if_broken, parse_gates
from stackweight.history.figures import Figures as SideFigures
from stackweight.history.markdown import change_markdown, escape
from stackweight.history.model import Change
from stackweight.history.plain import money, number
from stackweight.repo.errors import RepoError
from stackweight.repo.files import write_atomic
from stackweight.repo.look import Look
from stackweight.repo.pricing import LocalPricer
from stackweight.repo.remote import Remote
from stackweight.repo.work import Session

__all__ = ["Build", "Ci", "Markdown", "check_history", "figures_of_look", "look_markdown"]

TITLE: Final = "Cost and load"

Ci = Annotated[
    bool,
    typer.Option("--ci", help="For a build: never ask, show no progress, and print JSON."),
]
Markdown = Annotated[
    Path | None,
    typer.Option(
        "--markdown",
        help="Also write what changed and why to this file, as Markdown for a comment on a pull "
        "request.",
        metavar="FILE",
        dir_okay=False,
        show_default=False,
    ),
]


def _cost(side: SideFigures | None, *, priced: bool) -> Decimal | None:
    """Return a total, or ``None`` when it only says that nothing could be priced."""
    if side is None or not priced:
        return None
    known = not side.deployments or any(d.usd is not None for d in side.deployments)
    return side.total_usd if known else None


def figures_of_look(look: Look) -> Figures:
    """Return what the limits are held against: the folder and the scan before it.

    Without prices the size of a server is not known either, so how many users it holds is only
    an upper bound. A limit on it must not pass because of that.
    """
    before, after = look.before, look.after
    return Figures(
        cost=_cost(after, priced=look.priced),
        users=after.holds_users if after is not None and look.priced else None,
        cost_before=_cost(before, priced=look.priced),
        users_before=before.holds_users if before is not None and look.priced else None,
        first=look.session.tip is None,
        unpriced=[*after.unpriced, *after.partly_priced] if after is not None else (),
    )


def check_history(session: Session, remote: Remote | None) -> None:
    """Refuse to take a system for a first scan when its server may have scans of it.

    Nothing to compare with would keep every limit on a change, so a build could pass because a
    key may not read or a server is away.

    Raises:
        RepoError: There are scans on the server and none here, or nobody can say.
    """
    project = session.project
    if session.tip is not None or project.server is None or project.project_id is None:
        return
    msg = "there is no scan here to compare with"
    if remote is None:
        hint = f"This machine has no key for {project.server}, or --offline was given."
        raise RepoError(msg, hint=hint)
    if any(b.head is not None for b in remote.branches()):
        raise RepoError(msg, hint="Get the ones on the server first: stackweight pull")


def _change(look: Look, snapshots: Sequence[Path], remote: Remote | None) -> Change | None:
    """Return why the folder differs from the scan before it; ``None`` for a first scan."""
    session, tip = look.session, look.session.tip
    if tip is None:
        return None
    note = session.refs.notes.get(tip.id)
    if not snapshots and look.priced and remote is not None and note is not None:
        found = remote.preview(look.side, session.refs.head, note.scan_id, change=True).change
        if found is not None:
            return found
    return LocalPricer(snapshots).change(session.side(tip), look.side)


def look_markdown(look: Look, snapshots: Sequence[Path], remote: Remote | None) -> str:
    """Return a comment about what the folder changes."""
    if look.reading.failures:
        lines = [f"### {TITLE}: not every deployment could be read", ""]
        lines += [f"- {escape(f'{f.where}: {f.message}')}" for f in look.reading.failures]
        return "\n".join(lines) + "\n"
    change = _change(look, snapshots, remote)
    if change is not None and look.priced:
        return change_markdown(change, title=TITLE)
    figures = figures_of_look(look)
    name = escape(look.session.project.name)
    if change is None:
        said = [f"### {TITLE}: the first scan of {name}", ""]
        cost = f"It costs {money(figures.cost)} a month." if figures.cost is not None else ""
    else:
        said = [f"### {TITLE}: {'nothing changed' if look.same else f'{name} changed'}", ""]
        cost = escape(look.note or "")
    held = f"It holds {number(figures.users)} users." if figures.users is not None else ""
    said.append(" ".join(text for text in (cost, held) if text) or "It has no price and no load.")
    if change is not None and not look.same:
        said += ["", *(f"- {escape(step.label)}" for step in change.steps[:20])]
    return "\n".join(said) + "\n"


class Build(NamedTuple):
    """What a build asked for.

    Attributes:
        gates: The limits.
        markdown: Where the comment goes.
    """

    gates: Sequence[Gate] = ()
    markdown: Path | None = None

    @classmethod
    def of(cls, fail_if: Sequence[str] | None, markdown: Path | None) -> Build:
        """Read the options.

        Raises:
            GateError: A limit is not written like one.
        """
        return cls(parse_gates(fail_if), markdown)

    def before(self, session: Session, remote: Remote | None) -> None:
        """Check that there is something to compare with, when that matters."""
        if self.gates or self.markdown is not None:
            check_history(session, remote)

    def write(self, look: Look, snapshots: Sequence[Path], remote: Remote | None) -> None:
        """Write the comment, when one was asked for."""
        if self.markdown is None:
            return
        write_atomic(self.markdown, look_markdown(look, snapshots, remote).encode("utf-8"))

    def passed(self, look: Look) -> list[str]:
        """Return a line for each limit that is passed, for the JSON answer."""
        return broken(self.gates, figures_of_look(look))

    def end(self, look: Look) -> None:
        """End with exit code 5 when a limit is passed.

        Raises:
            typer.Exit: It is.
        """
        end_if_broken(self.gates, figures_of_look(look))
