"""Matrix 5: versions of a system, compared, branched, merged, brought back.

Every case is a pair of versions under load. Whatever changed between them, each side has to
have the total and the limits that a plain evaluation of its content gives, the steps have to add
up to the last digit, and reading the pair backwards has to give the same steps with the other
sign. Where the change is simple, what it costs is worked out by hand.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final

import pytest
import yaml
from click.testing import Result
from support import small_clusters as clusters
from support import small_systems as small
from support.full_matrix import full, some
from support.history import assert_adds_up
from support.matrix_checks import (
    BASELINE,
    evaluate,
    evaluator,
    holds,
    official_rows,
    price_source,
    read,
)
from typer.testing import CliRunner

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.cli.app import app
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.history.explain import explain
from stackweight.history.merge import MergeSide, merge_systems
from stackweight.history.model import Change
from stackweight.history.system import Part, SystemSettings, assemble
from stackweight.history.version import Version
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

AT: Final = datetime(2026, 12, 25, tzinfo=UTC)
HOUR: Final = small.HOURS
SERVER: Final = HOUR * Decimal("0.101") + 20 * Decimal("0.0912")
"""One m6i.large with its disk, a month."""
USERS: Final = 200


def load(users: float = USERS, cloud: str = "aws", ms: float = 10) -> str:
    """Return the definition of a small system in which each user sends a request a second."""
    document = yaml.safe_load(small.load_text(cloud, 1, ms))
    document["drivers"]["users"] = {"kind": "count", "value": users, "unit": "users"}
    document["drivers"]["rate"]["per"] = "users"
    document["actions"]["view"]["rate"] = "drivers.rate * drivers.users"
    return str(yaml.safe_dump(document, sort_keys=False))


def _version(
    stack: ParsedStack,
    text: str | None = None,
    *,
    engine: Evaluator | None = None,
    scenario: Scenario = BASELINE,
) -> Version:
    definitions = compile_definitions(text) if text is not None else None
    return Version(stack, definitions, scenario, engine or evaluator())


@dataclass(frozen=True)
class Pair:
    """Two versions and, where it is simple, what the second costs more, by hand."""

    before: Version
    after: Version
    more: Decimal | None = None


type Make = Callable[[Path], Pair]


def _aws(root: Path, kind: str = "terraform", *edits: tuple[str, str]) -> ParsedStack:
    """Write and read the AWS system with some text replaced."""
    small.system(root, "aws", kind)
    for old, new in edits:
        found = [p for p in root.rglob("*") if p.is_file() and old in p.read_text(encoding="utf-8")]
        assert found, old
        for path in found:
            path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return read(root)


def _edit(*edits: tuple[str, str], more: Decimal | None = None) -> Make:
    """One Terraform system, and the same after some edits."""

    def make(root: Path) -> Pair:
        before, after = _aws(root / "a"), _aws(root / "b", "terraform", *edits)
        return Pair(_version(before, load()), _version(after, load()), more)

    return make


def _loads(one: str | None, two: str | None) -> Make:
    def make(root: Path) -> Pair:
        stack = _aws(root)
        return Pair(_version(stack, one), _version(stack, two))

    return make


def _formats(cloud: str, one: str, two: str) -> Make:
    """The same system in another framework costs the same."""

    def make(root: Path) -> Pair:
        parts = [read(small.system(root / kind, cloud, kind)) for kind in (one, two)]
        text = load(cloud=cloud)
        return Pair(_version(parts[0], text), _version(parts[1], text), Decimal(0))

    return make


def _part(root: Path, name: str, cloud: str, kind: str) -> Part:
    return Part(name, name, read(small.system(root / name, cloud, kind)))


def _system(*parts: Part, **settings: object) -> ParsedStack:
    return assemble(list(parts), SystemSettings.model_validate(settings), lambda: AT)


def _deployment_added(cloud: str, kind: str) -> Make:
    def make(root: Path) -> Pair:
        base, stage = _part(root, "base", "aws", "terraform"), _part(root, "stage", cloud, kind)
        after = _system(base, stage, order=["base", "stage"])
        more = small.CLOUDS[cloud].at_rest
        return Pair(_version(_system(base), load()), _version(after, load()), more)

    return make


def _turned(make: Make) -> Make:
    def other(root: Path) -> Pair:
        pair = make(root)
        more = -pair.more if pair.more is not None else None
        return Pair(pair.after, pair.before, more)

    return other


def _deployment_renamed(root: Path) -> Pair:
    part = _part(root, "base", "aws", "terraform")
    other = _part(root, "mail", "azure", "bicep")
    before = _system(part, other)
    after = _system(part, replace(other, name="post", root="post"))
    return Pair(_version(before, load()), _version(after, load()), Decimal(0))


def _marked_as_copy(root: Path) -> Pair:
    parts = _part(root, "live", "aws", "terraform"), _part(root, "staging", "azure", "arm")
    before = _system(*parts)
    after = _system(*parts, roles={"staging": "copy"})
    more = -small.CLOUDS["azure"].at_rest
    return Pair(_version(before, load()), _version(after, load()), more)


def _prices(root: Path) -> Pair:
    """m6i.large gets a tenth cheaper; the code stays."""
    stack = _aws(root)
    rows = [
        r.model_copy(update={"usd_per_unit": r.usd_per_unit * Decimal("0.9")})
        if r.attributes.get("instanceType") == "m6i.large"
        else r
        for r in official_rows()
    ]
    cheaper = Evaluator(
        Catalog.load_builtin(), price_source(rows), LibraryBenchmarks.load_builtin()
    )
    more = -2 * HOUR * Decimal("0.0101")
    after = _version(stack, load(), engine=cheaper)
    return Pair(_version(stack, load()), after, more)


def _everything(root: Path) -> Pair:
    """Prices, load, code and framework at once."""
    prices = _prices(root / "p")
    after = _aws(root / "b", "cloudformation", ("db.m6i.large", "db.t3.medium"))
    return Pair(prices.before, _version(after, load(300), engine=prices.after.evaluator))


def _discount(root: Path) -> Pair:
    """A tenth off everything on AWS."""
    stack = _aws(root)
    cheaper = BASELINE.model_copy(
        update={"pricing": PricingAdjustments(discount_pct={"aws": Decimal(10)})}
    )
    return Pair(_version(stack, load()), _version(stack, load(), scenario=cheaper))


def _cluster(root: Path) -> Pair:
    """Servers of one's own give way to a cluster: other addresses, another definition."""
    small.write(root / "b", clusters.CLUSTERS["eks"])
    small.write(root / "b", clusters.OBJECTS["manifests"]())
    after = read(root / "b")
    return Pair(_version(_aws(root / "a"), load()), _version(after, clusters.load_text(100)))


_MODULE: Final = {
    "main.tf": """
    provider "aws" { region = "ap-south-1" }
    module "shop" { source = "./shop" }
    """,
}


def _into_a_module(root: Path) -> Pair:
    before = _aws(root / "a")
    code = (root / "a" / "main.tf").read_text(encoding="utf-8")
    body = "\n".join(line for line in code.splitlines() if not line.startswith("provider"))
    after = read(small.write(root / "b", {**_MODULE, "shop/main.tf": body}))
    return Pair(_version(before, load()), _version(after, load()), Decimal(0))


_SECOND_BUCKET: Final = 'resource "aws_s3_bucket" "more" { bucket = "shop-more" }\n'
_QUEUE: Final = 'resource "aws_sqs_queue" "jobs" { name = "shop-jobs" }'
_ZONE: Final = '"ap-south-1a"\n  tags'

PAIRS: Final[Mapping[str, Make]] = {
    "nothing": _edit(more=Decimal(0)),
    "a-larger-server": _edit(('"m6i.large"', '"m7i.large"'), more=2 * HOUR * Decimal("0.00505")),
    "a-smaller-server": _edit(('"m6i.large"', '"t3.medium"')),
    "a-server-nobody-knows": _edit(('"m6i.large"', '"m99.fantastic"')),
    "two-servers-more": _edit(("count             = 2", "count             = 4"), more=2 * SERVER),
    "one-server-less": _edit(("count             = 2", "count             = 1"), more=-SERVER),
    "a-larger-disk": _edit(("volume_size = 20", "volume_size = 200"), more=360 * Decimal("0.0912")),
    "another-kind-of-disk": _edit(('volume_type = "gp3"', 'volume_type = "gp2"')),
    "a-larger-database": _edit(
        ("allocated_storage = 100", "allocated_storage = 500"), more=400 * Decimal("0.131")
    ),
    "a-second-zone": _edit(
        ('engine            = "postgres"', 'engine = "postgres"\n  multi_az = true')
    ),
    "a-bucket-more": _edit((_QUEUE, f"{_QUEUE}\n{_SECOND_BUCKET}"), more=Decimal(0)),
    "a-queue-less": _edit((_QUEUE, "")),
    "a-renamed-server": _edit(('"aws_instance" "web"', '"aws_instance" "front"'), more=Decimal(0)),
    "another-tag": _edit(('{ role = "web" }', '{ role = "web", team = "shop" }'), more=Decimal(0)),
    "into-a-module": _into_a_module,
    "more-users": _loads(load(200), load(350)),
    "too-many-users": _loads(load(200), load(2000)),
    "slower-code": _loads(load(200), load(200, ms=15)),
    "the-first-load": _loads(None, load()),
    "the-load-gone": _loads(load(), None),
    "terraform-to-cloudformation": _formats("aws", "terraform", "cloudformation"),
    "ansible-to-cdk": _formats("aws", "ansible", "cdk"),
    "arm-to-bicep": _formats("azure", "arm", "bicep"),
    "terraform-to-ansible-on-google-cloud": _formats("gcp", "terraform", "ansible"),
    "servers-to-a-cluster": _cluster,
    "a-deployment-more-on-azure": _deployment_added("azure", "bicep"),
    "a-deployment-less-on-google-cloud": _turned(_deployment_added("gcp", "terraform")),
    "a-deployment-with-another-name": _deployment_renamed,
    "a-deployment-becomes-a-copy": _marked_as_copy,
    "other-prices": _prices,
    "a-discount": _discount,
    "everything-at-once": _everything,
}


def _same_inputs(pair: Pair) -> bool:
    one, two = pair.before, pair.after
    texts = {v.definitions.source if v.definitions else None for v in (one, two)}
    return len(texts) == 1 and one.evaluator is two.evaluator and one.scenario == two.scenario


def _matches(change: Change, one: Version, two: Version) -> None:
    """Both sides are what a plain evaluation of their content gives."""
    for side, version in ((change.before, one), (change.after, two)):
        plain = evaluate(
            version.stack, version.definitions, version.scenario, engine=version.evaluator
        )
        assert side.total_usd == plain.estimate.totals.total_usd
    for scene in change.scenes:
        for capacity, version in ((scene.before, one), (scene.after, two)):
            plain = evaluate(
                version.stack, version.definitions, version.scenario, engine=version.evaluator
            )
            if version.definitions is None or plain.load is None or capacity.holds_users is None:
                continue
            until = holds(plain)[2]
            assert capacity.holds_users == pytest.approx(capacity.users * until, rel=0.001)


_ALWAYS: Final = [
    *("nothing", "a-larger-server", "two-servers-more", "a-renamed-server", "into-a-module"),
    *("more-users", "the-first-load", "terraform-to-cloudformation", "arm-to-bicep"),
    *("a-deployment-more-on-azure", "a-deployment-becomes-a-copy", "other-prices"),
    "everything-at-once",
]


@pytest.mark.parametrize("name", some(PAIRS, _ALWAYS))
def test_a_pair(tmp_path: Path, name: str) -> None:
    pair = PAIRS[name](tmp_path)
    there, back = explain(pair.before, pair.after), explain(pair.after, pair.before)
    _matches(there, pair.before, pair.after)
    _matches(back, pair.after, pair.before)
    assert_adds_up(there)
    assert_adds_up(back)
    assert back.delta_usd == -there.delta_usd
    if _same_inputs(pair):  # other prices or users apply to other code on the way back
        assert sorted(s.usd or 0 for s in there.steps) == sorted(-(s.usd or 0) for s in back.steps)
    if pair.more is not None:
        assert there.delta_usd == pytest.approx(pair.more, abs=Decimal("0.000001"))
    if name == "nothing":
        assert there.steps == []
    assert explain(pair.after, pair.after).steps == []


# -- branches, merges and what was there before --------------------------------------------------


def _same(one: ParsedStack, two: ParsedStack, text: str) -> None:
    """Two systems cost the same, hold the same and answer as fast."""
    a, b = evaluate(one, text), evaluate(two, text)
    assert a.estimate.totals == b.estimate.totals
    assert a.load is not None
    assert b.load is not None
    assert holds(a) == holds(b)
    for x, y in zip(a.load.latency, b.load.latency, strict=True):
        assert (x.mean_ms, x.p95_ms, x.p99_ms) == (y.mean_ms, y.p95_ms, y.p99_ms)


def test_a_merge_is_what_both_sides_made(tmp_path: Path) -> None:
    base, site = (
        _part(tmp_path, "base", "aws", "terraform"),
        _part(tmp_path, "site", "azure", "arm"),
    )
    larger = Part("base", "base", _aws(tmp_path / "x", "terraform", ("= 2\n", "= 3\n")))
    batch = _part(tmp_path, "batch", "gcp", "terraform")
    before = _system(base, site)
    ours, theirs = _system(larger, site), _system(base, site, batch)
    merged = merge_systems(MergeSide(before), MergeSide(ours), MergeSide(theirs), at=AT)
    assert merged.conflicts == []
    assert merged.stack is not None
    _same(merged.stack, _system(larger, site, batch), load())


def test_a_merge_of_a_removed_deployment(tmp_path: Path) -> None:
    base, site = (
        _part(tmp_path, "base", "aws", "terraform"),
        _part(tmp_path, "site", "azure", "arm"),
    )
    before = _system(base, site)
    merged = merge_systems(MergeSide(before), MergeSide(before), MergeSide(_system(base)), at=AT)
    assert merged.stack is not None
    _same(merged.stack, _system(base), load())


def test_two_steps_are_one(tmp_path: Path) -> None:
    """From one to three through two is the way from one to three."""
    stacks = [
        _aws(tmp_path / str(n), "terraform", ("count             = 2", f"count             = {n}"))
        for n in (1, 2, 3)
    ]
    one, two, three = (_version(s, load()) for s in stacks)
    whole = explain(one, three)
    assert whole.delta_usd == explain(one, two).delta_usd + explain(two, three).delta_usd
    assert_adds_up(whole)


# -- the same on the command line ----------------------------------------------------------------


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    folder = tmp_path_factory.mktemp("prices")
    out: list[str] = []
    for provider in ("aws", "azure", "gcp"):
        path = folder / f"{provider}.jsonl.gz"
        rows = [r for r in official_rows() if r.provider == provider]
        write_snapshot(iter(rows), path, provider=provider, source="matrix", created_at=AT)
        out += ["--prices", str(path)]
    return out


class Desk:
    """A project in a folder, driven by the commands a person types."""

    def __init__(self, folder: Path, prices: list[str]) -> None:
        self.folder, self.prices = folder, prices
        small.system(folder / "base", "aws", "terraform")
        self.load(USERS)
        self.run("scan", *prices)

    def load(self, users: float) -> None:
        path = self.folder / ".stackweight" / "load"
        path.parent.mkdir(exist_ok=True)
        path.write_text(load(users), encoding="utf-8")

    def _call(self, *args: str) -> Result:
        out = CliRunner().invoke(app, [*args])
        if out.exception is not None and not isinstance(out.exception, SystemExit):
            raise out.exception
        return out

    def run(self, *args: str, code: int = 0) -> str:
        out = self._call(*args, "-C", str(self.folder))
        assert out.exit_code == code, out.output
        return out.output

    def push(self, message: str) -> Decimal:
        self.run("push", "-m", message)
        return self.total()

    def total(self, which: str = "HEAD") -> Decimal:
        return Decimal(json.loads(self.run("log", which, "--json"))[0]["total_usd"])

    def servers(self, count: int) -> None:
        path = self.folder / "base" / "main.tf"
        lines = path.read_text(encoding="utf-8").splitlines()
        lines = [
            f"  count             = {count}" if line.strip().startswith("count") else line
            for line in lines
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def evaluated(self) -> Decimal:
        """What ``evaluate`` says about the files as they are."""
        definition = str(self.folder / ".stackweight" / "load")
        out = self._call(
            *("evaluate", str(self.folder), *self.prices),
            *("--definitions", definition, "--format", "json"),
        )
        assert out.exit_code == 0, out.output
        return Decimal(json.loads(out.stdout)["estimate"]["totals"]["total_usd"])


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prices: list[str]) -> Desk:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "ana")
    monkeypatch.setenv("COLUMNS", "200")
    for name in ("URL", "PROJECT", "KEY", "KEY_FILE"):
        monkeypatch.delenv(f"STACKWEIGHT_AGENT_{name}", raising=False)
    return Desk(tmp_path / "shop", prices)


@full
def test_each_push_has_the_total_of_its_own_code_and_load(desk: Desk) -> None:
    """Ten pushes with a server more or less and another load each: all keep their own total."""
    expected = []
    for n in range(1, 11):
        desk.servers(1 + n % 4)
        desk.load(50 * n)
        assert desk.push(f"Step {n}") == desk.evaluated()
        expected.append(desk.total())
    listed = json.loads(desk.run("log", "--json"))
    assert [Decimal(row["total_usd"]) for row in reversed(listed)] == expected


def test_a_branch_and_back(desk: Desk) -> None:
    start = desk.push("Start")
    desk.run("branch", "bigger")
    desk.servers(4)
    assert desk.push("Four") == desk.evaluated()
    desk.run("switch", "main")
    assert desk.total() == start
    change = json.loads(desk.run("diff", "main", "bigger", "--json"))
    text = json.dumps(change)
    assert f"{(2 * SERVER).normalize()}" in text


@full
def test_a_merge_on_the_command_line(desk: Desk) -> None:
    desk.push("Start")
    desk.run("branch", "site")
    small.system(desk.folder / "site", "azure", "bicep")
    desk.push("A site")
    desk.run("switch", "main")
    for path in sorted((desk.folder / "site").iterdir()):
        path.unlink()
    (desk.folder / "site").rmdir()
    desk.servers(3)
    desk.push("A third server")
    desk.run("merge", "site")
    small.system(desk.folder / "site", "azure", "bicep")
    assert desk.total() == desk.evaluated()


@pytest.mark.parametrize("command", ["undo", "restore"])
def test_going_back(desk: Desk, command: str) -> None:
    """The older version comes back whole, its load too, as a new scan."""
    first = desk.push("Start")
    desk.servers(4)
    desk.load(390)
    second = desk.push("Four, and more users")
    assert second != first
    desk.run(command, *(["HEAD~1"] if command == "restore" else []))
    assert desk.total() == first
    assert len(json.loads(desk.run("log", "--json"))) == 3


@full
def test_a_deployment_leaves_and_comes_back(desk: Desk) -> None:
    small.system(desk.folder / "site", "azure", "arm")
    both = desk.push("Both")
    kept = {p: p.read_bytes() for p in (desk.folder / "site").iterdir()}
    for path in kept:
        path.unlink()
    (desk.folder / "site").rmdir()
    # The load reaches nothing on Azure, so its storage account is counted at a light use: 10 GB,
    # 100,000 reads and 10,000 writes a month.
    light_use = 10 * Decimal("0.0208") + 10 * Decimal("0.004") + Decimal("0.05")
    without = both - small.CLOUDS["azure"].at_rest - light_use
    assert desk.push("Gone") == desk.evaluated() == without
    (desk.folder / "site").mkdir()
    for path, data in kept.items():
        path.write_bytes(data)
    assert desk.push("Back") == both


@full
def test_another_framework_on_a_branch(desk: Desk) -> None:
    start = desk.push("Start")
    desk.run("branch", "cloudformation")
    (desk.folder / "base" / "main.tf").unlink()
    small.system(desk.folder / "base", "aws", "cloudformation")
    assert desk.push("Now a template") == start
