"""``stackweight define``: asking, answering in a script, and what is shown afterwards."""

import json
import shutil
from pathlib import Path

import pytest
import yaml
from click import unstyle
from click.testing import Result
from typer.testing import CliRunner

from stackweight.cli.app import app

FIXTURES = Path(__file__).parent.parent / "fixtures"
SERVERLESS = FIXTURES / "stacks" / "cloudformation" / "serverless_app"

FEED = """\
apiVersion: apps/v1
kind: Deployment
metadata: {name: feed, namespace: shop}
spec:
  replicas: 3
  selector: {matchLabels: {app: feed}}
  template:
    metadata: {labels: {app: feed}}
    spec:
      containers:
        - name: feed
          image: registry.example.com/shop/feed:1.4
          env:
            - name: QUEUE_URL
              value: "https://sqs.ap-south-1.amazonaws.com/123456789012/shop-events"
            - {name: DB_HOST, value: "shop-primary.c9akciq32rmr.ap-south-1.rds.amazonaws.com"}
          resources: {requests: {cpu: 500m, memory: 512Mi}, limits: {memory: 512Mi}}
"""


def run(*args: object, answers: str = "") -> Result:
    return CliRunner().invoke(app, ["define", *(str(a) for a in args)], input=answers)


@pytest.fixture
def person(monkeypatch: pytest.MonkeyPatch) -> None:
    """Somebody sits at the terminal."""
    monkeypatch.setattr("stackweight.cli.define_ask.interactive", lambda: True)


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The photo shop with a new feed service, as the current directory."""
    root = Path(shutil.copytree(FIXTURES / "systems" / "photo_shop", tmp_path / "shop"))
    (root / "k8s" / "feed").mkdir(parents=True)
    (root / "k8s" / "feed" / "feed.yaml").write_text(FEED)
    monkeypatch.chdir(root)
    return root


@pytest.mark.usefixtures("person")
def test_only_what_the_scan_could_not_tell_is_asked(shop: Path) -> None:
    # Yes, staging is a copy; EKS; its region and machines as suggested; 25 followers.
    result = run(".", answers="1\n1\n\n\n25\n")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "How does work reach feed?\n  From events, when a photo is shared\n" in out
    assert "How many times does feed run for each photo? [1]\n" in out
    shown = out[out.index("Share a photo now goes on like this, for 200,000 users:") :]
    rows = [line.split() for line in shown.splitlines()[1:8]]
    assert ["feed", "feed", "347", "/s"] in [row[:4] for row in rows]
    assert "Over its limit: feed (" in out
    assert "--copy staging --cluster k8s/feed:service=eks,region=ap-south-1," in out
    assert "times: 25, through:" in (shop / "load.yaml").read_text()


@pytest.mark.usefixtures("person")
def test_a_question_mark_says_why_and_a_wrong_answer_is_asked_again(shop: Path) -> None:
    before = (shop / "load.yaml").read_text()
    result = run(".", "--copy", "staging", "--cluster", "service=eks,region=ap-south-1,"
                 "node_type=m7i.large", answers="?\nlots\n25\n")  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "a message to each of 25 followers" in result.stdout
    assert "'lots' is not a number; try 25, 10,000 or 1.5k" in result.stdout
    assert (shop / "load.yaml").read_text() != before


@pytest.mark.usefixtures("person")
def test_answers_that_end_early_write_nothing(shop: Path) -> None:
    before = (shop / "load.yaml").read_text()
    result = run(".", answers="1\n1\n")
    assert result.exit_code == 1
    assert "nothing was written" in result.stderr
    assert (shop / "load.yaml").read_text() == before
    assert not [p.name for p in shop.iterdir() if p.name.startswith(".")]


def test_a_script_gives_answers_or_takes_the_suggestions(tmp_path: Path) -> None:
    file = tmp_path / "load.yaml"
    result = run(SERVERLESS, "--load", file, "--yes", "--set", "users=20k",
                 "--set", "uploads.stored=300GB")  # fmt: skip
    assert result.exit_code == 0, result.output
    data = yaml.safe_load(file.read_text())
    assert data["drivers"]["users"]["value"] == 20_000
    assert data["usage"][0]["figures"] == {"stored_bytes": "300GB"}
    assert "Next: stackweight evaluate" in result.stdout
    again = run(SERVERLESS, "--load", file)
    assert again.exit_code == 0, again.output
    assert "Nothing is left to fill in." in again.stdout


def test_without_a_terminal_the_open_questions_are_listed(tmp_path: Path) -> None:
    result = run(SERVERLESS, "--load", tmp_path / "load.yaml", "--set", "users=5")
    assert result.exit_code == 2
    assert "  add_photo.per_user  How many requests does each person send" in result.stderr
    assert "users  How many" not in result.stderr
    assert "--set KEY=VALUE" in result.stderr
    assert not (tmp_path / "load.yaml").exists()


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("nobody=5", "no question has the key nobody; the keys are: users, peak_factor"),
        ("users=many", "users: 'many' is not a number"),
        ("users", "--set takes key=value"),
    ],
)
def test_a_wrong_answer_in_a_script_stops_it(tmp_path: Path, given: str, message: str) -> None:
    result = run(SERVERLESS, "--load", tmp_path / "load.yaml", "--yes", "--set", given)
    assert result.exit_code != 0
    assert message in " ".join(unstyle(result.output).replace("│", " ").split())
    assert not (tmp_path / "load.yaml").exists()


@pytest.mark.usefixtures("shop")
def test_the_questions_can_be_listed_for_a_script() -> None:
    result = run(".", "--list")
    assert result.exit_code == 0, result.output
    questions = {q["key"]: q for q in json.loads(result.stdout)}
    assert questions["staging.role"]["suggestion"] == "copy"
    assert questions["feed.from"]["answered_by_the_code"] is True
    assert questions["feed.times"]["why"]


def test_a_broken_load_file_is_not_touched(shop: Path) -> None:
    (shop / "load.yaml").write_text("version: 1\nactions:\n  a: {rate: 'drivers.no', ops: {}}\n")
    before = (shop / "load.yaml").read_text()
    result = run(".", "--yes")
    assert result.exit_code == 1
    assert "load.yaml has errors; fix them first" in result.stderr
    assert (shop / "load.yaml").read_text() == before


def test_the_numbers_can_be_asked_again(shop: Path) -> None:
    result = run(".", "--yes", "--edit", "--copy", "staging", "--set", "users=300000")
    assert result.exit_code == 0, result.output
    assert "users: {kind: count, value: 300000, unit: users}" in (shop / "load.yaml").read_text()


# -- in a project ------------------------------------------------------------------------------


def call(*args: str, answers: str = "") -> Result:
    return CliRunner().invoke(app, list(args), input=answers)


@pytest.fixture
def project(shop: Path) -> Path:
    """The shop as a project whose load is known, before the feed service was added."""
    feed = (shop / "k8s").rename(shop.parent / "later")
    assert call("scan", "--offline").exit_code == 0
    (shop / "load.yaml").rename(shop / ".stackweight" / "load")
    feed.rename(shop / "k8s")
    return shop


@pytest.mark.usefixtures("person")
def test_a_new_service_from_scan_to_push(project: Path) -> None:
    assert call("define", "--copy", "staging", answers="1\n\n\n1\n").exit_code == 0
    # Take that back: this is about the feed service from the start.
    (project / ".stackweight" / "load").write_text(
        (FIXTURES / "systems" / "photo_shop" / "load.yaml").read_text()
    )
    scan = call("scan", "--offline")
    assert scan.exit_code == 0, scan.output
    assert "1 thing to fill in: how busy feed is.   Next: stackweight define" in scan.stdout
    done = call("define", answers="25\n")
    assert done.exit_code == 0, done.output
    assert done.stdout.startswith(
        "How does work reach feed?\n"
        "  From events, when a photo is shared\n"
        "How many times does feed run for each photo? [1]\n"
    )
    assert "Share a photo now goes on like this, for 200,000 users:\n" in done.stdout
    assert done.stdout.endswith("   Next: stackweight push\n")
    again = call("scan", "--offline")
    assert "to fill in" not in again.stdout
    assert "Next: stackweight push" in again.stdout


def test_decisions_about_deployments_are_kept(project: Path) -> None:
    result = call("define", "--copy", "staging")
    assert (result.exit_code, result.stdout) == (
        0,
        "staging is a copy: it gets a total of its own.\n",
    )
    kept = (project / ".stackweight" / "project").read_text()
    assert 'name = "staging"\nroot = "staging"\nframework = "terraform"\nrole = "copy"' in kept
    assert call("define", "--live", "staging").exit_code == 0
    # It was asked and answered, so it is no question any more.
    questions = json.loads(call("define", "--list").stdout)
    assert "staging.role" not in [q["key"] for q in questions]
    assert "looks like a test" not in call("scan", "--offline").stdout


@pytest.mark.usefixtures("project")
@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--copy", "nobody"], "no deployment is called nobody; there are base, archive, feed"),
        (["--owner", "aws_s3_bucket.x=base"], "write ADDRESS=DEPLOYMENT; declared more than once"),
    ],
)
def test_a_decision_about_nothing_is_refused(args: list[str], message: str) -> None:
    result = call("define", *args)
    assert result.exit_code == 1
    assert message in result.stderr


def test_who_counts_a_thing_two_of_them_declare(project: Path) -> None:
    (project / "reports").mkdir()
    (project / "reports" / "main.tf").write_text(
        'provider "aws" {\n  region = "ap-south-1"\n}\n'
        'resource "aws_s3_bucket" "media" {\n  bucket = "shop-media"\n}\n'
    )
    result = call("define", "--owner", "infra:aws_s3_bucket.media=reports")
    assert result.exit_code == 0, result.output
    assert result.stdout == "infra:aws_s3_bucket.media counts in reports.\n"
    assert "Counted once, in reports" in call("scan", "--offline").stdout
    assert call("define", "--owner", "infra:aws_s3_bucket.media=both").exit_code == 0
    assert "Overlap" not in call("scan", "--offline").stdout
    wrong = call("define", "--owner", "infra:aws_s3_bucket.media=photos")
    assert wrong.exit_code == 1
