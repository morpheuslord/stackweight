"""The history commands on one machine, without a server: the words, the figures, the refusals."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from click.testing import Result
from support.fixture_snapshot import PHOTO_SHOP, photo_shop_snapshots
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.repo.project import Repository

BICEP = """\
resource photos 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'shopphotos'
  location: 'centralindia'
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
}
"""


FEED = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: feed
spec:
  replicas: 2
  selector:
    matchLabels: {app: feed}
  template:
    metadata:
      labels: {app: feed}
    spec:
      containers:
        - name: feed
          image: ghcr.io/example/feed:1.4
          resources:
            requests: {cpu: 500m, memory: 512Mi}
          env:
            - name: EVENTS_URL
              value: https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events
"""


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    files = photo_shop_snapshots(tmp_path_factory.mktemp("prices"))
    return [text for path in files for text in ("--prices", str(path))]


class Shop:
    """The photo shop in a folder of its own, with its prices known to the project."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def run(self, *args: str, code: int = 0) -> str:
        out = CliRunner().invoke(app, [*args, "-C", str(self.folder)])
        if out.exception is not None and not isinstance(out.exception, SystemExit):
            raise out.exception
        assert out.exit_code == code, out.output
        return out.output

    def edit(self, name: str, old: str, new: str) -> None:
        path = self.folder / name
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")


def on_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "ana")
    monkeypatch.setenv("COLUMNS", "200")
    for name in ("URL", "PROJECT", "KEY", "KEY_FILE"):
        monkeypatch.delenv(f"STACKWEIGHT_AGENT_{name}", raising=False)


@pytest.fixture(scope="module")
def scanned(tmp_path_factory: pytest.TempPathFactory, prices: list[str]) -> Path:
    """The shop after its first scan; every test gets a copy."""
    folder = tmp_path_factory.mktemp("scanned") / "shop"
    shutil.copytree(PHOTO_SHOP, folder)
    shutil.rmtree(folder / "staging")
    (folder / ".stackweight").mkdir()
    (folder / "load.yaml").rename(folder / ".stackweight" / "load")
    with pytest.MonkeyPatch.context() as monkeypatch:
        on_this_machine(monkeypatch)
        Shop(folder).run("scan", *prices)
    return folder


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scanned: Path) -> Shop:
    on_this_machine(monkeypatch)
    return Shop(Path(shutil.copytree(scanned, tmp_path / "shop")))


def pushed(shop: Shop, message: str = "Start") -> str:
    return shop.run("push", "-m", message)


def total(shop: Shop, which: str = "HEAD") -> Decimal:
    rows = json.loads(shop.run("log", which, "--json"))
    return Decimal(rows[0]["total_usd"])


# -- scan and push -----------------------------------------------------------------------------


def test_a_scan_shows_the_system_and_records_nothing(shop: Shop) -> None:
    out = shop.run("scan")
    assert out == (
        "shop, 3 deployments read together\n"
        "  base      Terraform   AWS     ./infra       5   new\n"
        "  archive   Terraform   Azure   ./archive     2   new\n"
        "  photos    Terraform   AWS     ./photos      2   new\n"
        "\n"
        "  Linked   photos uses events, in base\n"
        "  Clouds   photos to archive crosses from AWS to Azure, +4 ms, $2,086 a month\n"
        "\n"
        "  Price   $4,633 a month\n"
        "  Holds   397,241 users\n"
        "\n"
        "Nothing is saved yet.   Next: stackweight push\n"
    )
    assert "main has no scan yet" in shop.run("log", code=1)


def test_the_totals_are_those_of_evaluate_to_the_cent(shop: Shop, prices: list[str]) -> None:
    """Pushed, merged and read by ``evaluate``: the same code and load cost the same."""
    pushed(shop)

    def evaluated() -> Decimal:
        load = str(shop.folder / ".stackweight" / "load")
        args = ["evaluate", str(shop.folder), *prices, "--definitions", load, "--format", "json"]
        out = CliRunner().invoke(app, args)
        assert out.exit_code == 0, out.output
        return Decimal(json.loads(out.stdout)["estimate"]["totals"]["total_usd"])

    assert total(shop) == evaluated()
    shop.run("branch", "memory")
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    pushed(shop, "More memory")
    shop.run("switch", "main")
    shop.edit("photos/main.tf", "= 2048", "= 1024")
    shop.edit("infra/main.tf", "count         = 2", "count         = 3")
    pushed(shop, "A third server")
    assert "main takes photos from memory." in shop.run("merge", "memory")
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    assert total(shop) == evaluated()
    assert "Nothing changed since #4." in shop.run("scan")


def test_a_comment_is_no_change(shop: Shop) -> None:
    pushed(shop)
    path = shop.folder / "infra" / "main.tf"
    path.write_text("# a comment\n\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    assert "infra/main.tf" in shop.run("status")
    assert "Nothing changed since #1." in shop.run("push")
    assert "No file changed since #1." in shop.run("status")


def test_a_renamed_resource_can_be_recorded(shop: Shop) -> None:
    """A load that names it reaches it no more, so the price moves without another setting."""
    pushed(shop)
    shop.edit("photos/main.tf", '"resize"', '"shrink"')
    shop.edit("photos/main.tf", "function.resize.", "function.shrink.")
    out = shop.run("scan")
    assert out.count("moved") == 1
    assert "Nothing changed" not in out
    pushed(shop, "Another name")
    assert "Nothing changed since #2." in shop.run("push")
    # Who set the memory is still known, under both names.
    rows = json.loads(shop.run("blame", "shrink", "--json"))
    assert {row["setting"]: row["scan"] for row in rows}["memory_size"] == "#1"


def test_all_or_nothing(shop: Shop) -> None:
    pushed(shop)
    path = shop.folder / "photos" / "main.tf"
    path.write_text(path.read_text(encoding="utf-8") + 'resource "a" {\n', encoding="utf-8")
    shop.edit("infra/main.tf", "count         = 2", "count         = 3")
    out = shop.run("push", "-m", "Third server", code=1)
    assert out == (
        "  ok   base, archive\n"
        "  no   photos   photos/main.tf, line 26: unexpected input\n"
        "\n"
        "Nothing was saved, because one of the 3 couldn't be read.\n"
        "Fix it and push again, or keep the last good version of photos:\n"
        "  stackweight push --keep photos\n"
    )
    assert len(json.loads(shop.run("log", "--json"))) == 1
    kept = shop.run("push", "--keep", "photos")
    assert "Saved as #2 on main. photos is still from #1, and says so everywhere." in kept
    assert "kept from #1" in shop.run("show")
    wrong = shop.run("push", "--keep", "nothing", code=1)
    assert "the last scan has no deployment with that name (it has: base, archive, photos)" in wrong


def test_a_deployment_that_is_not_there_any_more(shop: Shop) -> None:
    pushed(shop)
    shutil.rmtree(shop.folder / "archive")
    assert "  archive is gone" in shop.run("scan")
    assert "archive: removed" in shop.run("push") + shop.run("log")


def test_a_file_that_reads_as_nothing_is_not_a_deployment_that_is_gone(shop: Shop) -> None:
    site = shop.folder / "hosts" / "site.yml"
    site.parent.mkdir()
    site.write_text("- hosts: all\n  tasks: []\n", encoding="utf-8")
    pushed(shop)
    site.write_text("hosts: all\n", encoding="utf-8")
    out = shop.run("push", code=1)
    assert "hosts: nothing in it reads as Ansible any more" in out
    assert "stackweight push --keep hosts" in out
    site.write_text("- hosts: [all\n", encoding="utf-8")
    out = shop.run("push", code=1)
    assert "hosts/site.yml, line 2: expected" in out
    assert "stackweight push --keep hosts" in out


def test_another_framework_needs_a_branch(shop: Shop) -> None:
    pushed(shop)
    shutil.rmtree(shop.folder / "archive")
    (shop.folder / "archive").mkdir()
    (shop.folder / "archive" / "main.bicep").write_text(BICEP, encoding="utf-8")
    told = (
        "archive was Terraform and is Bicep now. Nothing was saved.\n"
        "Put it on a branch:   stackweight branch bicep\n"
    )
    assert shop.run("scan") == told
    assert shop.run("push", "-m", "Move", code=1) == told
    assert shop.run("branch", "bicep") == (
        "On branch bicep, from scan #1. The other 2 deployments come along unchanged.\n"
    )
    out = shop.run("push", "-m", "Move the archive to Bicep")
    assert "Saved as #2 on bicep." in out
    # The load still names the Terraform address, so the storage costs nothing for a while.
    new = "bicep.azurerm_storage_account.photos"
    assert f".stackweight/load names azurerm_storage_account.photos, which is {new} now" in out
    change = json.loads(shop.run("diff", "main", "bicep", "--json"))
    assert Decimal(change["before"]["total_usd"]) == total(shop, "main")
    assert Decimal(change["after"]["total_usd"]) == total(shop, "bicep")
    assert "archive: Terraform to Bicep. base, photos: same\n" in shop.run("diff", "main", "bicep")
    lost = "names azurerm_storage_account.photos, which is not in the code"
    assert lost in shop.run("scan")
    shop.edit(".stackweight/load", "azurerm_storage_account.photos", new)
    assert "names" not in shop.run("scan")
    # On the branch itself, it goes back to where the branch came from.
    merged = shop.run("merge", "bicep")
    assert merged == "main takes archive from bicep. Its Terraform history stays.\n"
    assert "main, at #3" in shop.run("status")


def test_no_users_are_claimed_when_a_server_has_no_known_size(shop: Shop) -> None:
    """A machine that isn't in the price list would otherwise look as if it had no limit."""
    pushed(shop)
    shop.edit("infra/main.tf", "m6i.large", "m6i.metal")
    held = "  Holds   not known: the size of api-1 and api-2 comes with a price, which is missing\n"
    assert held in shop.run("scan")
    out = shop.run("scan", "--fail-if", "users<1000", code=5)
    assert "limit passed: users<1000" in out
    assert held in shop.run("push", "-m", "Metal")
    assert "  Holds   397,241 users before, not known now\n" in shop.run("diff", "1", "2")
    assert "users" not in shop.run("log").splitlines()[0]


def test_a_stage_on_another_cloud(shop: Shop) -> None:
    pushed(shop)
    (shop.folder / "feed").mkdir()
    (shop.folder / "feed" / "feed.yaml").write_text(FEED, encoding="utf-8")
    out = shop.run("scan")
    assert "feed      Kubernetes   no cluster named   ./feed" in out
    assert "what feed runs on" in out
    on = "service=gke,region=asia-south1,node_type=e2-standard-4"
    shop.run("scan", "--cluster", on)
    shop.run("define", "--yes")
    out = shop.run("scan")
    assert "feed      Kubernetes   Google Cloud   ./feed" in out
    crossing = next(line for line in out.splitlines() if "base to feed" in line)
    assert "base to feed crosses from AWS to Google Cloud, +" in crossing
    assert " ms, $" in crossing
    pushed(shop, "Add the feed")
    # The pods have no price of their own: their nodes do, and nothing else is said of them.
    step = next(line for line in shop.run("diff", "1", "2").splitlines() if "+ feed" in line)
    assert step.split() == ["+", "feed", "+$0", "Deployment"]
    # Somebody else's folder has no such setting. What was said is in the scan.
    project = shop.folder / ".stackweight" / "project"
    text = project.read_text(encoding="utf-8")
    assert f'runs_on = "{on}"\n' in text
    project.write_text(text.replace(f'runs_on = "{on}"\n', ""), encoding="utf-8")
    assert "Nothing changed since #2." in shop.run("scan")
    out = shop.run("scan", "--cluster", "service=eks,region=ap-south-1,node_type=m7i.large")
    assert "feed      Kubernetes   AWS     ./feed" in out


def test_a_folder_outside_the_project(shop: Shop, tmp_path: Path) -> None:
    pushed(shop)
    (shop.folder / "photos").rename(tmp_path / "functions")
    out = shop.run("scan", "--with", f"photos={tmp_path / 'functions'}")
    assert "../functions" in out
    assert "no change" in out
    assert "photos is gone" not in out
    # It is remembered.
    assert "Nothing changed since #1." in shop.run("push")
    (tmp_path / "functions").rename(tmp_path / "elsewhere")
    assert "there is no ../functions" in shop.run("push", code=1)


def test_only_some_folders(shop: Shop) -> None:
    out = CliRunner().invoke(app, ["scan", str(shop.folder / "infra"), "-C", str(shop.folder)])
    assert "shop, 1 deployment read" in out.output
    assert "shop, 1 deployment read" in shop.run("scan")
    out = CliRunner().invoke(app, ["scan", str(shop.folder), "-C", str(shop.folder)])
    assert "3 deployments" in out.output
    shop.run("config", "ignore", "archive, photos")
    assert "shop, 1 deployment read" in shop.run("scan")


def test_a_broken_load_definition_saves_nothing(shop: Shop) -> None:
    pushed(shop)
    (shop.folder / ".stackweight" / "load").write_text("version: 1\nactions: 3\n")
    assert "the load definition has errors" in shop.run("push", code=2)
    assert len(json.loads(shop.run("log", "--json"))) == 1


def test_nothing_to_read(tmp_path: Path) -> None:
    out = CliRunner().invoke(app, ["push", "-C", str(tmp_path)])
    assert out.exit_code == 1
    assert "no infrastructure code found" in out.output


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo terminal")
def test_a_person_is_asked_where_it_goes(shop: Shop) -> None:
    """On a terminal, a push shows every check and asks; the answer decides."""
    pushed(shop)
    shop.edit("infra/main.tf", "count         = 2", "count         = 3")
    out = _on_a_terminal(shop, ["push", "-m", "Third server"], "1\n")
    assert "  ok   3 deployments, 10 resources, nothing counted twice" in out
    assert "  ok   prices found for AWS and Azure" in out
    assert "  ok   load reaches every deployment" in out
    assert "  Price   $4,633 to $" in out
    assert "Save all 3 as\n  1  the next commit on main, after #1\n" in out
    assert "  2  a new scan, with a history of its own\n[1] 1\n" in out
    assert out.endswith("Saved as #2 on main.\nSkip the question with --commit or --new-scan.\n")
    shop.edit("infra/main.tf", "count         = 3", "count         = 4")
    out = _on_a_terminal(shop, ["push", "-m", "Again"], "2\nrewrite\n")
    assert "Saved as #3 on rewrite." in out
    assert [r["parents"] for r in json.loads(shop.run("log", "rewrite", "--json"))] == [[]]


def _on_a_terminal(shop: Shop, args: list[str], answers: str) -> str:
    import pty

    env = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS")}
    child, terminal = pty.fork()
    if child == 0:  # pragma: no cover - another process
        os.chdir(shop.folder)
        line = [sys.executable, "-m", "stackweight", *args]
        os.execve(sys.executable, line, {**env, "NO_COLOR": "1"})  # noqa: S606  # nosec B606
    out = b""
    until = time.monotonic() + 60
    left = answers.splitlines(keepends=True)
    while time.monotonic() < until:
        try:
            out += os.read(terminal, 4096)
        except OSError:
            break
        if left and out.endswith((b"] ", b"]: ")):
            os.write(terminal, left.pop(0).encode())
    os.waitpid(child, 0)
    text = out.decode().replace("\r\n", "\n")
    return _escapes(text)


def _escapes(text: str) -> str:
    import re

    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", text)


# -- looking back ------------------------------------------------------------------------------


def test_log_and_its_ranges(shop: Shop) -> None:
    pushed(shop, "One")
    for i, name in enumerate(("Two", "Three"), start=2):
        shop.edit("infra/main.tf", f"count         = {i}", f"count         = {i + 1}")
        pushed(shop, name)

    def messages(*args: str) -> list[str]:
        return [r["message"] for r in json.loads(shop.run("log", "--json", *args))]

    assert messages() == ["Three", "Two", "One"]
    assert messages("HEAD~1") == ["Two", "One"]
    assert messages("1..HEAD") == ["Three", "Two"]
    assert messages("-n", "1") == ["Three"]
    assert "(HEAD -> main)" in shop.run("log")
    assert "the history doesn't go back that far" in shop.run("log", "HEAD~9", code=1)
    assert "there is no scan 99" in shop.run("show", "99", code=1)


def test_diff(shop: Shop) -> None:
    pushed(shop)
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    here = shop.run("diff")
    assert here.startswith("photos: changed. base, archive: same\n\n  ~ resize   +$135")
    assert "memory_size: 1024 to 2048" in here
    assert here.endswith("\n  Price   $4,633 to $4,769    +$136\n  Holds   397,241 users in both\n")
    pushed(shop, "More memory")
    assert shop.run("diff", "1", "2") == here == shop.run("diff", "1..main")
    shop.edit(".stackweight/load", "value: 60", "value: 50")
    pushed(shop, "Fewer views")
    load = shop.run("diff", "load@1", "load@2")
    assert load.startswith("  ~ views_per_user   60 to 50\n  Price   ")
    assert "there is no load@3 on main (there is: load@1 to load@2)" in shop.run(
        "diff", "load@1", "load@3", code=1
    )
    stat = shop.run("diff", "--stat", "1", "2")
    assert "0 added, 1 changed, 0 removed" in stat
    change = json.loads(shop.run("diff", "1", "2", "--json"))
    assert Decimal(change["delta_usd"]) == total(shop, "2") - total(shop, "1")


def test_diff_without_prices_shows_what_changed_and_no_money(shop: Shop) -> None:
    pushed(shop)
    shop.run("config", "prices", "--unset")
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    out = shop.run("diff")
    assert "memory_size: 1024 to 2048" in out
    assert "$" not in out


def test_blame(shop: Shop) -> None:
    pushed(shop)
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    pushed(shop, "More memory")
    out = shop.run("blame", "resize")
    first, *_ = [line for line in out.splitlines() if "memory_size" in line]
    assert first.split()[:4] == ["memory_size", "2048", "#2", "ana"]
    rows = {r["setting"]: r for r in json.loads(shop.run("blame", "resize", "--json"))}
    assert rows["timeout"]["scan"] == "#1"
    assert Decimal(rows["memory_size"]["after_usd"]) > Decimal(rows["memory_size"]["before_usd"])
    assert "there is no resource nothing" in shop.run("blame", "nothing", code=1)
    assert "aws_lambda_function.resize" in shop.run("blame", "aws_lambda_function.resizer", code=1)


# -- branches ----------------------------------------------------------------------------------


def test_branches(shop: Shop) -> None:
    assert "main has no scan yet" in shop.run("branch", "early", code=1)
    pushed(shop)
    shop.run("switch", "-c", "idea")
    assert "Already on idea." in shop.run("switch", "idea")
    assert "there is a branch idea already" in shop.run("branch", "idea", code=1)
    assert "a name can't be a number" in shop.run("branch", "42", code=1)
    shop.edit("photos/main.tf", "= 1024", "= 2048")
    pushed(shop, "Idea")
    listed = shop.run("branch")
    assert "* idea" in listed
    assert "1 ahead of main" in listed
    assert "you are on idea" in shop.run("branch", "-d", "idea", code=1)
    shop.run("switch", "main")
    assert "idea has scans that no other branch has" in shop.run("branch", "-d", "idea", code=1)
    assert "idea is called better now." in shop.run("branch", "idea", "-m", "better")
    assert "Deleted the branch better." in shop.run("branch", "-D", "better")
    assert "there is no branch better" in shop.run("switch", "better", code=1)
    assert "main can't be merged into itself" in shop.run("merge", "main", code=1)


def test_a_merge_with_a_conflict(shop: Shop) -> None:
    pushed(shop)
    shop.run("branch", "big")
    shop.edit("photos/main.tf", "= 1024", "= 4096")
    pushed(shop, "Much more")
    shop.run("switch", "main")
    shop.edit("photos/main.tf", "= 4096", "= 2048")
    pushed(shop, "More")
    out = shop.run("merge", "big", code=1)
    assert "photos was changed on both sides, in different ways" in out
    assert "stackweight merge --continue --ours photos" in out
    assert "merging big isn't finished" in shop.run("merge", "big", code=1)
    assert "The merge is forgotten." in shop.run("merge", "--abort")
    assert "there is no merge to go on with" in shop.run("merge", "--continue", code=1)
    assert "there is no deployment nope" in shop.run("merge", "big", "--ours", "nope", code=1)
    assert "main takes photos from big." in shop.run("merge", "big", "--theirs", "all")
    assert "main has everything big has." in shop.run("merge", "big")
    assert "merged as #4" in shop.run("branch")


def test_undo_brings_the_load_back_too(shop: Shop) -> None:
    load = shop.folder / ".stackweight" / "load"
    first = load.read_text(encoding="utf-8")
    pushed(shop)
    shop.edit(".stackweight/load", "value: 60", "value: 50")
    pushed(shop, "Fewer views")
    out = shop.run("undo")
    assert "Back to #1, Start. It is #3 on main." in out
    assert load.read_text(encoding="utf-8") == first
    assert total(shop) == total(shop, "1")
    assert "main is what #1 is already." in shop.run("undo", "1")


def test_live_and_tags(shop: Shop) -> None:
    pushed(shop)
    assert "No scan is marked as live. Mark one with stackweight live 1." in shop.run("live")
    assert "#1 is live now." in shop.run("live", "HEAD")
    assert "live" in shop.run("log")
    assert "#1 is live: Start" in shop.run("live")
    shop.run("tag", "v1")
    assert json.loads(shop.run("tag", "--json")) == {"live": "#1", "v1": "#1"}
    assert "there is a tag v1 already" in shop.run("branch", "v1", code=1)
    shop.run("tag", "-d", "v1")
    assert "there is no tag v1" in shop.run("tag", "-d", "v1", code=1)


# -- the project -------------------------------------------------------------------------------


def test_it_is_found_from_a_folder_inside(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed(shop)
    monkeypatch.chdir(shop.folder / "infra")
    out = CliRunner().invoke(app, ["status"])
    assert "shop, on main, at #1 Start" in out.output


def test_outside_a_project(tmp_path: Path) -> None:
    out = CliRunner().invoke(app, ["log", "-C", str(tmp_path)])
    assert out.exit_code == 2
    assert "Start one here with stackweight init." in out.output


def test_git_is_left_alone(shop: Shop) -> None:
    (shop.folder / ".git").mkdir()
    pushed(shop)
    assert not list((shop.folder / ".git").iterdir())
    assert not (shop.folder / ".gitignore").exists()
    assert "history/" in (shop.folder / ".stackweight" / ".gitignore").read_text()


@pytest.mark.parametrize(
    "line", ['key = "abc"', 'author = "swk_abcd1234_ABCDEFGH"', 'api_token = "x"']
)
def test_a_key_in_the_project_file_is_refused(shop: Shop, line: str) -> None:
    path = shop.folder / ".stackweight" / "project"
    path.write_text(f"{line}\n{path.read_text()}")
    out = shop.run("scan", code=2)
    assert "has a key or a password in it" in out
    assert "ABCDEFGH" not in out


def test_settings_survive_being_written_again(shop: Shop) -> None:
    pushed(shop)
    repo = Repository.find(shop.folder)
    project = repo.project()
    project.name = 'Shop "one" \\ two\u2028'
    project.deployments[1].role = "copy"
    project.deployments[1].copy_of = "base"
    repo.save_project(project)
    assert repo.project() == project
    repo.save_owners({'a["b"]': "base"})
    assert repo.owners() == {'a["b"]': "base"}


def test_config(shop: Shop) -> None:
    assert "author is Ana Lima now." in shop.run("config", "author", "Ana Lima")
    pushed(shop)
    assert json.loads(shop.run("log", "--json"))[0]["author"] == "Ana Lima"
    assert "there is no setting colour" in shop.run("config", "colour", code=2)
    assert "author is - now." in shop.run("config", "author", "--unset")


def test_completion(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    pushed(shop)
    monkeypatch.chdir(shop.folder)

    def words(*typed: str) -> list[str]:
        out = CliRunner().invoke(app, ["completion", "words", "--", *typed])
        return out.stdout.split()

    assert {"scan", "status", "switch"} <= set(words("s"))
    assert words("switch", "m") == ["main"]
    assert words("push", "--ke") == ["--keep"]
    assert words("push", "--keep", "ph") == ["photos"]
    assert words("nothing", "x") == []
    for shell in ("bash", "zsh", "fish"):
        assert (
            "stackweight completion words" in CliRunner().invoke(app, ["completion", shell]).stdout
        )
    assert CliRunner().invoke(app, ["completion", "tcsh"]).exit_code == 2


@pytest.mark.perf
def test_status_answers_at_once(shop: Shop) -> None:
    pushed(shop)

    def seconds(call: Callable[[], Result]) -> float:
        start = time.process_time()
        assert call().exit_code == 0
        return time.process_time() - start

    args = ["status", "-C", str(shop.folder)]
    assert min(seconds(lambda: CliRunner().invoke(app, args)) for _ in range(3)) < 0.1


BROKEN = "Resources:\n  Disk:\n    Type: AWS::EC2::Volume\n    Properties: {Size: [}\n"


@pytest.mark.parametrize("ignored", ["old", "old/", "*/templates"])
def test_a_broken_file_in_an_ignored_folder_does_not_stop_a_push(shop: Shop, ignored: str) -> None:
    broken = shop.folder / "old" / "templates" / "disk.yaml"
    broken.parent.mkdir(parents=True)
    broken.write_text(BROKEN)
    assert "old/templates/disk.yaml" in shop.run("push", code=1)
    shop.run("config", "ignore", ignored)
    assert "disk.yaml" not in shop.run("push")
    assert len(json.loads(shop.run("log", "--json"))) == 1


def test_a_broken_file_counts_only_in_the_folders_asked_for(shop: Shop) -> None:
    for folder in ("old", "infra/more"):
        (shop.folder / folder).mkdir(parents=True)
        (shop.folder / folder / "disk.yaml").write_text(BROKEN)
    out = CliRunner().invoke(app, ["scan", str(shop.folder / "infra"), "-C", str(shop.folder)])
    assert "infra/more/disk.yaml" in out.output
    assert "old/disk.yaml" not in out.output


def test_a_folder_pattern_leaves_out_the_code_below_it(shop: Shop) -> None:
    (shop.folder / "old" / "templates").mkdir(parents=True)
    (shop.folder / "old" / "templates" / "disk.yaml").write_text(
        BROKEN.replace("[}", "50, AvailabilityZone: ap-south-1a}")
    )
    assert "4 deployments" in shop.run("scan")
    shop.run("config", "ignore", "*/templates")
    assert "3 deployments" in shop.run("scan")
