"""The guide on scanning from a terminal and the reference name commands and options there are."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
import typer.main
from typer.core import TyperGroup

from stackweight.cli.app import app

DOCS = Path(__file__).parents[4] / "docs"
GUIDE = DOCS / "getting-started" / "agent.md"
REFERENCE = DOCS / "reference" / "cli.md"
OWN = (
    *("scan", "push", "status", "log", "diff", "show", "blame"),
    *("branch", "switch", "merge", "tag", "undo", "restore", "live"),
    *("init", "clone", "fetch", "pull", "remote", "config"),
)


def options_of(name: str) -> set[str]:
    root = typer.main.get_command(app)
    assert isinstance(root, TyperGroup)
    command = root.get_command(typer.Context(root), name)
    assert command is not None, name
    if isinstance(command, TyperGroup):
        return set()  # its own commands have their own options
    return {o for p in command.params for o in (*p.opts, *p.secondary_opts)}


def written() -> list[list[str]]:
    """Return every command line in the guide, in blocks and in the text."""
    text = GUIDE.read_text(encoding="utf-8").replace("\\\n", " ")
    found = re.findall(r"(?m)^\s*(?:\$ |- |run: )?(stackweight [a-z].*)$", text)
    found += re.findall(r"`(stackweight [^`]+)`", text)
    return [shlex.split(re.split(r" > |   ", line)[0], comments=True) for line in found]


def test_every_command_in_the_guide_is_there() -> None:
    lines = written()
    assert len(lines) > 50
    for _, name, *rest in lines:
        known = options_of(name)
        used = {w.partition("=")[0] for w in rest if w.startswith("-") and w != "-"}
        assert not known or used <= known, f"stackweight {name} {' '.join(rest)}"


@pytest.mark.parametrize("name", OWN)
def test_the_reference_has_every_option(name: str) -> None:
    text = REFERENCE.read_text(encoding="utf-8")
    usage = re.search(rf"(?m)^stackweight {name} .*$", text)
    assert usage is not None
    said = text if name in ("scan", "push") else usage[0]
    missing = {
        o for o in options_of(name) if o.startswith("--") and o != "--help" and o not in said
    }
    # A short form is enough where the table below spells it out.
    short = {"--delete": "-d", "--move": "-m", "--message": "-m", "--max-count": "-n",
             "--create": "-c"}  # fmt: skip
    assert {o for o in missing if short.get(o, "?") not in said} == set()
