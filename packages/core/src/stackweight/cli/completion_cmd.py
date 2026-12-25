"""``stackweight completion``: names and options at the press of Tab, in bash, zsh and fish.

The scripts ask ``stackweight completion words`` with what is typed so far. It answers from the
list of commands and the history here, so branches, tags and deployments complete too.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Annotated, Final

import typer
from typer.core import TyperCommand, TyperGroup

from stackweight.cli.repo_basics import fail
from stackweight.repo.errors import EXIT_USAGE, RepoError
from stackweight.repo.project import Repository
from stackweight.repo.store import Refs

__all__ = ["completion_for", "words"]

_SCRIPTS: Final = {
    "bash": """\
_stackweight() {
  local IFS=$'\\n' word="${COMP_WORDS[COMP_CWORD]}"
  COMPREPLY=($(compgen -W "$(stackweight completion words -- \\
    "${COMP_WORDS[@]:1:COMP_CWORD}" 2>/dev/null)" -- "$word"))
}
complete -o default -F _stackweight stackweight
""",
    "zsh": """\
#compdef stackweight
_stackweight() {
  local -a found
  found=("${(@f)$(stackweight completion words -- "${(@)words[2,CURRENT]}" 2>/dev/null)}")
  if [[ -n "${found[1]}" ]]; then compadd -a found; else _files; fi
}
compdef _stackweight stackweight
""",
    "fish": """\
function __stackweight_words
    set -l typed (commandline -opc) (commandline -ct)
    stackweight completion words -- $typed[2..-1] 2>/dev/null
end
complete -c stackweight -a "(__stackweight_words)"
""",
}


def _branches(refs: Refs) -> list[str]:
    return sorted({*refs.branches, *refs.server})


def _scans(refs: Refs) -> list[str]:
    return [*_branches(refs), *sorted(refs.tags), "HEAD"]


def _deployments(repo: Repository, refs: Refs) -> list[str]:
    tip = refs.tip
    return [p.name for p in repo.store.commit(tip).parts] if tip is not None else []


_REFS: Final[dict[str, Callable[[Refs], list[str]]]] = {
    "branch": _branches,
    "switch": _branches,
    "merge": _branches,
    "log": _scans,
    "diff": _scans,
    "show": _scans,
    "undo": _scans,
    "restore": _scans,
    "live": _scans,
    "tag": _scans,
}
_TAKES_DEPLOYMENT: Final = frozenset({"--keep", "--ours", "--theirs", "--copy"})


type _Load = Callable[[str], TyperCommand | TyperGroup]
"""Imports one command by its name."""


def _options(command: TyperCommand | TyperGroup) -> list[str]:
    return sorted({o for p in command.params for o in p.opts if o.startswith("--")} | {"--help"})


def words(typed: Sequence[str], names: Collection[str], load: _Load) -> list[str]:
    """Return what the last of ``typed`` may become, among the commands ``names``."""
    last = typed[-1] if typed else ""
    if len(typed) < 2:
        found = [*names, "--help", "--version"]
        return [w for w in found if w.startswith(last)]
    name = typed[0]
    if name not in names:
        return []
    if last.startswith("-"):
        return [o for o in _options(load(name)) if o.startswith(last)]
    with contextlib.suppress(RepoError):
        repo = Repository.look(Path())
        if repo is None:
            return []
        refs = repo.store.refs()
        if typed[-2] in _TAKES_DEPLOYMENT:
            return [n for n in _deployments(repo, refs) if n.startswith(last)]
        if name in _REFS:
            return [n for n in _REFS[name](refs) if n.startswith(last)]
    return []


def completion_for(names: Collection[str], load: _Load) -> Callable[..., None]:
    """Return the command that completes the commands ``names``."""

    def completion_cmd(
        shell: Annotated[str, typer.Argument(help="bash, zsh or fish.")],
        typed: Annotated[list[str] | None, typer.Argument(hidden=True)] = None,
    ) -> None:
        """Print the script that completes commands, branches and scans at the press of Tab."""
        if shell == "words":
            for word in words(typed or [""], names, load):
                typer.echo(word)
            return
        if shell not in _SCRIPTS:
            raise fail(
                f"there is no completion for {shell} (there is: bash, zsh, fish)", code=EXIT_USAGE
            )
        typer.echo(_SCRIPTS[shell], nl=False)

    return completion_cmd
