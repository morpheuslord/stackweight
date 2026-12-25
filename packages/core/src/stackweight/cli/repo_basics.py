"""What every history command shares and that loads fast: folders, questions, colours, errors."""

from __future__ import annotations

import contextlib
import os
import pydoc
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.errors import StackweightError
from stackweight.history.plain import FRAMEWORK_NAMES, money, whole_users
from stackweight.repo.errors import EXIT_FAILED, RepoError

__all__ = [
    "FOLLOWS",
    "MINUS",
    "Folder",
    "Json",
    "answering",
    "delta",
    "fail",
    "framework",
    "interactive",
    "moved",
    "page",
    "plain",
    "price_line",
    "say",
    "table",
    "users",
    "when",
]

MINUS: Final = "\N{MINUS SIGN}"
FOLLOWS: Final = "\N{DOWNWARDS ARROW WITH TIP RIGHTWARDS}"
_ASCII: Final[Mapping[str, str]] = {MINUS: "-", FOLLOWS: ">", "…": "..."}
_WHOLE: Final = 10
_COLOURS: Final = re.compile(r"\x1b\[[0-9;]*m")

Folder = Annotated[
    Path,
    typer.Option(
        "-C",
        help="Work as if started in this folder.",
        metavar="DIR",
        exists=True,
        file_okay=False,
        show_default=False,
    ),
]
Json = Annotated[bool, typer.Option("--json", help="Print the answer as JSON.")]


# -- ending and asking -------------------------------------------------------------------------


def interactive() -> bool:
    """Whether somebody is there to answer a question."""
    return sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("CI")


def fail(message: str, *, hint: str | None = None, code: int = EXIT_FAILED) -> typer.Exit:
    """Print what went wrong and what helps, and return how the command ends."""
    typer.echo(plain(f"error: {message}"), err=True)
    if hint is not None:
        typer.echo(plain(hint), err=True)
    return typer.Exit(code=code)


@contextlib.contextmanager
def answering() -> Iterator[None]:
    """End the command with a plain message when something it needs is wrong."""
    try:
        yield
    except RepoError as exc:
        raise fail(str(exc), hint=exc.hint, code=exc.exit_code) from None
    except StackweightError as exc:
        raise fail(str(exc), code=getattr(exc, "exit_code", EXIT_FAILED)) from None
    except KeyboardInterrupt:
        typer.echo("\nstopped", err=True)
        raise typer.Exit(code=130) from None


# -- printing ----------------------------------------------------------------------------------


def plain(text: str) -> str:
    """Return text a terminal without these signs can still show (some of Windows' can't)."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        for sign, instead in _ASCII.items():
            text = text.replace(sign, instead)
    return text


def say(text: str = "") -> None:
    """Print a line of an answer."""
    typer.echo(plain(text))


def page(lines: Sequence[str]) -> None:
    """Print a long answer, through the pager on a terminal as git does."""
    text = plain("\n".join(lines))
    height = 0
    with contextlib.suppress(OSError):
        height = os.get_terminal_size().lines
    if interactive() and height and len(lines) >= height:
        os.environ.setdefault("LESS", "FRX")
        pydoc.pager(text)
    elif lines:
        typer.echo(text)


def table(rows: Sequence[Sequence[str]], *, right: frozenset[int] = frozenset()) -> list[str]:
    """Return rows as columns, two spaces in and three apart."""
    if not rows:
        return []
    widths = [max(len(_bare(r[i])) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = []
        for i, cell in enumerate(row):
            wide = max(widths[i], 3) if i in right else widths[i]
            space = " " * (wide - len(_bare(cell)))
            cells.append(space + cell if i in right else cell + space)
        lines.append(f"  {'   '.join(cells)}".rstrip())
    return lines


def _bare(text: str) -> str:
    """Return text without its colours, for its width."""
    return _COLOURS.sub("", text)


def framework(name: str) -> str:
    """Return a framework as people write it."""
    return {str(k): v for k, v in FRAMEWORK_NAMES.items()}.get(name, name)


def when(at: str) -> str:
    """Return a time in this machine's own zone, to the minute."""
    return datetime.fromisoformat(at).astimezone().strftime("%Y-%m-%d %H:%M")


# -- money and users ---------------------------------------------------------------------------


def delta(value: Decimal) -> str:
    """Return a difference with its sign, coloured by what it means for the bill."""
    text = money(value, signed=True).replace("-", MINUS)
    if value == 0:
        return "+$0"
    return typer.style(text, fg=typer.colors.RED if value > 0 else typer.colors.GREEN)


def moved(before: Decimal, after: Decimal) -> str:
    """Return the difference of two amounts as they are shown, so that it fits them.

    ``$4,633 to $4,627`` differ by ``$6``, whatever the cents say. A difference that disappears
    in the rounding is shown with its cents.
    """
    whole = min(abs(before), abs(after)) >= _WHOLE
    shown = round(after) - round(before) if whole else 0
    if not shown:
        return delta(after - before)
    text = f"{'+' if shown > 0 else MINUS}${abs(shown):,}"
    return typer.style(text, fg=typer.colors.RED if shown > 0 else typer.colors.GREEN)


def price_line(before: Decimal | None, after: Decimal) -> str:
    """Return ``Price   $1,148 to $1,203    +$55``."""
    if before is None:
        return f"  Price   {money(after)} a month"
    if before == after:
        return f"  Price   {money(after)}, same as before"
    return f"  Price   {money(before)} to {money(after)}    {moved(before, after)}"


def users(value: float | None) -> str:
    """Return a number of users as people say it."""
    return "an unknown number of" if value is None else f"{whole_users(value):,}"
