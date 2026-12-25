"""The guide on scanning from a terminal and the reference name commands and options there are."""

from __future__ import annotations

import re
import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import typer.main
from support.fixture_snapshot import (
    CREATED_AT,
    FIXTURES,
    PHOTO_SHOP,
    SOURCE,
    photo_shop_snapshots,
)
from typer.core import TyperGroup
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.pricing.snapshot_file import read_row_lines, write_snapshot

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


def plain(text: str) -> str:
    """Leave out what differs from one day and one machine to the next."""
    text = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "DATE", text)
    return re.sub(r"(?m)[ \t]+$", "", text)


def titled(name: str) -> str:
    """Return the file that the guide says to write."""
    text = GUIDE.read_text(encoding="utf-8")
    found = re.search(rf'```\w+ title="{re.escape(name)}"\n(.*?)```', text, re.DOTALL)
    assert found is not None, name
    return found[1]


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The shop as the guide has it at the start, with its prices beside it."""
    aws, azure = photo_shop_snapshots(tmp_path)
    aws.rename(tmp_path / "aws.jsonl.gz")
    azure.rename(tmp_path / "azure.jsonl.gz")
    write_snapshot(
        read_row_lines(FIXTURES / "pricing" / "snapshots" / "gcp_kubernetes.rows.jsonl"),
        tmp_path / "gcp.jsonl.gz",
        provider="gcp",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    root = Path(shutil.copytree(PHOTO_SHOP, tmp_path / "shop"))
    shutil.rmtree(root / "staging")
    (root / "load.yaml").unlink()
    monkeypatch.chdir(root)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Ana")
    monkeypatch.setenv("COLUMNS", "130")
    return root


def test_the_examples_are_what_it_prints(shop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Somebody who types along gets the figures of the guide.

    When this fails, a price or the load model changed: put the new output into the guide.
    """
    guide = plain(GUIDE.read_text(encoding="utf-8"))
    infra, photos = shop / "infra" / "main.tf", shop / "photos" / "main.tf"
    load = shop / ".stackweight" / "load"

    def edit(path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")

    def run(line: str, code: int = 0, answers: str | None = None) -> str:
        done = CliRunner().invoke(app, shlex.split(line)[1:], input=answers)
        assert done.exit_code == code, done.output
        return plain(done.output).rstrip()

    def shown(line: str, code: int = 0, part: Callable[[str], str] = str) -> None:
        """The guide has this command with what it prints."""
        assert f"$ {line}\n" in guide, line
        text = part(run(line, code))
        assert text in guide, f"the guide has other output for {line}:\n{text}"

    def answered(answers: str) -> None:
        """The guide has the last part of ``define``; before it, it has what a person types."""
        with monkeypatch.context() as patch:
            patch.setattr("stackweight.cli.define_ask.interactive", lambda: True)
            text = run("stackweight define", answers=answers)
        table = text[text.index("A request to api now goes on like this") :]
        assert table in guide, f"the guide has another table:\n{table}"

    def figures(text: str) -> str:
        return text[text.index("  Price") :]

    run("stackweight init")
    prices = " ".join(f"--prices ../{name}.jsonl.gz" for name in ("aws", "azure", "gcp"))
    shown(f"stackweight scan {prices}")
    answered("200k\n\n\n20\n1,2\n\n\n2,3\n4TB\n3TB\n")
    run('stackweight push -m "The shop as it is"')
    edit(infra, "count         = 2", "count         = 3")
    for line in ("status", "scan", "diff"):
        shown(f"stackweight {line}")
    run('stackweight push -m "A third API server" --commit')
    shown("stackweight log")
    shown("stackweight show")

    edit(infra, "count         = 3", "count         = 4")
    photos.write_text(photos.read_text(encoding="utf-8") + "}\n", encoding="utf-8")
    shown('stackweight push -m "Room for the sale"', code=1)
    shown('stackweight push --keep photos -m "Room for the sale"')
    photos.write_text(photos.read_text(encoding="utf-8").removesuffix("}\n"), encoding="utf-8")
    shown("stackweight blame api-1")

    (shop / "k8s" / "feed").mkdir(parents=True)
    (shop / "k8s" / "feed" / "feed.yaml").write_text(titled("k8s/feed/feed.yaml"))
    shown("stackweight scan")
    answered("3\n\n\n\n1\n")
    shown('stackweight push -m "Add the feed on Google Cloud" --commit')

    (shop / "archive" / "main.tf").unlink()
    (shop / "archive" / "main.bicep").write_text(titled("archive/main.bicep"))
    shown("stackweight scan")
    shown("stackweight branch bicep")
    shown('stackweight push -m "Move the archive to Bicep"')
    old, new = "archive:azurerm_storage_account.photos", "bicep.azurerm_storage_account.photos"
    assert f"`{old}`" in guide and f"`{new}`" in guide
    edit(load, old, new)
    shown('stackweight push -m "Point the load at the new archive"')
    shown("stackweight diff main bicep")
    shown("stackweight switch main")
    shown("stackweight merge bicep")
    shown("stackweight log --graph")

    run("stackweight branch big")
    edit(photos, "= 1024", "= 2048")
    run('stackweight push -m "Twice the memory"')
    run("stackweight switch main")
    edit(photos, "= 2048", "= 1536")
    run('stackweight push -m "More memory for the resizer" --commit')
    shown("stackweight merge big", code=1)
    run("stackweight merge --abort")
    shown("stackweight undo")
    edit(photos, "= 1536", "= 1024")
    edit(load, "value: 20, per: users", "value: 15, per: users")
    shown('stackweight push -m "Fewer requests per person" --commit')
    shown("stackweight diff load@3 load@4")
    shown("stackweight config")

    edit(infra, "count         = 4", "count         = 6")
    comment = 'stackweight scan --fail-if "cost>+3%" --markdown comment.md'
    shown(comment, code=5, part=figures)
