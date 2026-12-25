"""``stackweight define``: asking, answering in a script, and what is shown afterwards."""

import json
import shutil
from pathlib import Path

import pytest
import yaml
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
    monkeypatch.setattr("stackweight.cli.define_cmd.interactive", lambda: True)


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
    result = run(answers="1\n1\n\n\n25\n")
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
    result = run("--copy", "staging", "--cluster", "service=eks,region=ap-south-1,"
                 "node_type=m7i.large", answers="?\nlots\n25\n")  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "a message to each of 25 followers" in result.stdout
    assert "'lots' is not a number; try 25, 10,000 or 1.5k" in result.stdout
    assert (shop / "load.yaml").read_text() != before


@pytest.mark.usefixtures("person")
def test_answers_that_end_early_write_nothing(shop: Path) -> None:
    before = (shop / "load.yaml").read_text()
    result = run(answers="1\n1\n")
    assert result.exit_code == 1
    assert "nothing was written" in result.stderr
    assert (shop / "load.yaml").read_text() == before
    assert [p.name for p in shop.iterdir() if p.name.startswith(".")] == []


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
    assert message in " ".join(result.output.replace("│", " ").split())
    assert not (tmp_path / "load.yaml").exists()


@pytest.mark.usefixtures("shop")
def test_the_questions_can_be_listed_for_a_script() -> None:
    result = run("--list")
    assert result.exit_code == 0, result.output
    questions = {q["key"]: q for q in json.loads(result.stdout)}
    assert questions["staging.role"]["suggestion"] == "copy"
    assert questions["feed.from"]["answered_by_the_code"] is True
    assert questions["feed.times"]["why"]


def test_a_broken_load_file_is_not_touched(shop: Path) -> None:
    (shop / "load.yaml").write_text("version: 1\nactions:\n  a: {rate: 'drivers.no', ops: {}}\n")
    before = (shop / "load.yaml").read_text()
    result = run("--yes")
    assert result.exit_code == 1
    assert "load.yaml has errors; fix them first" in result.stderr
    assert (shop / "load.yaml").read_text() == before


def test_the_numbers_can_be_asked_again(shop: Path) -> None:
    result = run("--yes", "--edit", "--copy", "staging", "--set", "users=300000")
    assert result.exit_code == 0, result.output
    assert "users: {kind: count, value: 300000, unit: users}" in (shop / "load.yaml").read_text()
