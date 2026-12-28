"""Reading cloudg's files: what is kept, what is left behind and what is refused."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from support.running import SHOP, SUBSCRIPTION, asset, edge, write

from stackweight.security import CloudgError, LiveCloud, cloudg, read_cloudg

BUCKET = "arn:aws:s3:::media"
LAMBDA = "arn:aws:lambda:eu-west-1:123456789012:function:worker"


def test_only_the_settings_that_the_map_needs_are_kept(tmp_path: Path) -> None:
    rows = [
        asset(
            "aws",
            LAMBDA,
            "worker",
            memory_size=512,
            environment={"DB_PASSWORD": "swordfish-9"},
            description="swordfish-9",
            tags={"Name": "worker", "note": "swordfish-9"},
        )
    ]
    found = [
        {
            "title": "Environment holds DB_PASSWORD=swordfish-9",
            "severity": "HIGH",
            "resource_id": f"key-{LAMBDA}",
            "evidence": {"value": "swordfish-9"},
            "description": "swordfish-9",
            "source_tool": "prowler",
        }
    ]
    live = read_cloudg(write(tmp_path, rows, findings={"findings": found}))
    [worker] = live.resources
    assert worker.settings == {"memory_size": 512}
    assert worker.labels == {"name": "worker"}
    assert "swordfish" not in live.model_dump_json()


def test_a_whole_run_becomes_small_and_reads_back(tmp_path: Path) -> None:
    live = read_cloudg(SHOP / "changed")
    text = live.model_dump_json()
    assert len(text) < 60_000
    assert LiveCloud.model_validate_json(text) == live
    [account] = live.accounts
    assert (account.provider, account.id, account.regions) == ("aws", "123456789012", ["eu-west-1"])
    assert "sqs" in (account.steps or [])
    # One file of the folder is enough for a map without findings.
    alone = read_cloudg(SHOP / "changed" / "inventory-map.json")
    assert [r.id for r in alone.resources] == [r.id for r in live.resources]


def test_suppressed_and_nameless_findings_are_left_out(tmp_path: Path) -> None:
    rows = [asset("aws", BUCKET, "media")]
    base = {"severity": "LOW", "resource_arn": BUCKET}
    findings = [
        {**base, "title": "kept"},
        {**base, "title": "kept"},
        {**base, "title": "hidden", "is_suppressed": True},
        {**base, "title": ""},
        {**base, "title": "odd", "severity": "??"},
        "not an object",
    ]
    live = read_cloudg(write(tmp_path, rows, raw_findings=findings))
    assert [(f.title, f.resource, f.tool) for f in live.findings] == [("kept", BUCKET, "cloudg")]


def test_another_run_with_other_keys_still_finds_its_resources(tmp_path: Path) -> None:
    """The findings of ``cloudg audit`` come with a list of their own."""
    folder = write(tmp_path, [asset("aws", BUCKET, "media")])
    later = asset("aws", BUCKET, "media") | {"id": "other-key"}
    finding = {"title": "Open", "severity": "HIGH", "resource_id": "other-key"}
    document = {"assets": [later], "findings": [finding]}
    (folder / "findings.json").write_text(json.dumps(document), encoding="utf-8")
    assert [f.resource for f in read_cloudg(folder).findings] == [BUCKET]


def test_a_file_per_provider_is_read_when_there_is_no_map(tmp_path: Path) -> None:
    storage = f"{SUBSCRIPTION}/Microsoft.Storage/storageAccounts/shopfiles"
    rows = {
        "aws": asset("aws", BUCKET, "media"),
        "azure": asset(
            "azure",
            storage,
            "shopfiles",
            resource_type="Microsoft.Storage/storageAccounts",
            account_id="0000",
        ),
    }
    for name, row in rows.items():
        (tmp_path / f"inventory-{name}.json").write_text(json.dumps([row]), encoding="utf-8")
    live = read_cloudg(tmp_path)
    assert {r.id for r in live.resources} == {BUCKET, storage}
    assert [a.steps for a in live.accounts] == [None, None]


def test_the_edge_from_an_account_to_everything_is_no_link(tmp_path: Path) -> None:
    queue = "arn:aws:sqs:eu-west-1:123456789012:jobs"
    rows = [asset("aws", BUCKET, "media"), asset("aws", queue, "jobs")]
    edges = [edge(queue, BUCKET, "CONTAINS", hierarchy=True), edge(queue, "gone")]
    assert all(r.links == [] for r in read_cloudg(write(tmp_path, rows, edges)).resources)


def test_ways_that_are_broken_are_skipped_and_words_are_plain(tmp_path: Path) -> None:
    steps = ["0.0.0.0/0", f"key-{BUCKET}", "aws-account-admin:42", "saml-user:kim"]
    good = {
        "id": "one",
        "nodes": steps,
        "edges": [
            {"label": "INTERNET_EXPOSED"},
            {"label": "CONTAINS", "reversed": True},
            {"label": "SOMETHING_NEW"},
        ],
        "score": 99,
        "target_class": "admin",
    }
    broken = [
        {"id": "short", "nodes": ["a"], "edges": [], "score": 1},
        {"id": "no-score", "nodes": ["a", "b"], "edges": [{}]},
        {"id": "gap", "nodes": ["a", "b"], "edges": [], "score": 1},
    ]
    folder = write(
        tmp_path, [asset("aws", BUCKET, "media")], attack_paths={"paths": [good, *broken]}
    )
    live = read_cloudg(folder)
    assert live.paths_read
    [way] = live.paths
    assert way.score == 10
    assert [(s.name, s.how) for s in way.steps] == [
        ("the internet", None),
        ("media", "it is open to the internet"),
        ("administrator of account 42", "it holds the one before"),
        ("saml user kim", "something new"),
    ]


def test_ports_are_only_taken_where_every_rule_was_looked_at(tmp_path: Path) -> None:
    ids = [f"arn:aws:ec2:eu-west-1:123456789012:instance/i-{n}" for n in range(3)]
    nodes = [
        {"id": f"key-{ids[0]}", "status": "exact", "definite": {"tcp": ["22", "80-443"]}},
        {"id": f"key-{ids[1]}", "status": "approximate", "definite": {"tcp": ["22"]}},
        {"id": f"key-{ids[2]}", "status": "exact", "definite": {"udp": ["53"], "tcp": ["0-65535"]}},
    ]
    folder = write(
        tmp_path, [asset("aws", i, i[-3:]) for i in ids], reachability_exact={"nodes": nodes}
    )
    assert [r.internet_ports for r in read_cloudg(folder).resources] == [
        "22, 80-443",
        None,
        "all, udp 53",
    ]


@pytest.mark.parametrize(
    ("name", "content", "said"),
    [
        ("inventory-map.json", "{", "can't be read as JSON"),
        ("inventory-map.json", "[" * 100_000, "can't be read as JSON"),
        ("inventory-map.json", '{"assets": []}', "no map of a cloud"),
        ("inventory-map.json", '{"assets": {"a": 1}}', "no map of a cloud"),
        ("other.json", "{}", "no map of a cloud"),
    ],
)
def test_a_folder_without_a_map_says_how_to_make_one(
    tmp_path: Path, name: str, content: str, said: str
) -> None:
    (tmp_path / name).write_text(content, encoding="utf-8")
    with pytest.raises(CloudgError, match=said):
        read_cloudg(tmp_path)


def test_another_file_is_refused_with_a_word_on_the_folder(tmp_path: Path) -> None:
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")
    with pytest.raises(CloudgError, match="give the folder"):
        read_cloudg(tmp_path / "notes.json")


def test_a_file_that_is_too_large_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = write(tmp_path, [asset("aws", BUCKET, "media")])
    monkeypatch.setattr(cloudg, "MAX_FILE_BYTES", 10)
    with pytest.raises(CloudgError, match="larger than"):
        read_cloudg(folder)


def test_odd_values_do_not_stop_the_reading(tmp_path: Path) -> None:
    group = "arn:aws:ec2:eu-west-1:123456789012:security-group/sg-1"
    odd = asset(
        "aws",
        group,
        "odd",
        ingress_rules=[
            None,
            {"IpProtocol": 6, "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": 5}, "x"]},
            {"IpProtocol": "tcp", "FromPort": 22, "ToPort": None, "IpRanges": [{"CidrIp": "::/0"}]},
        ],
        tags={"Name": 7},
    )
    rows = [odd, {"provider": "AWS"}, asset("aws", BUCKET, "\x00media" + "x" * 5000)]
    folder = write(tmp_path, rows, steps={"aws": {"s3": "FAILED", "ec2": "PARTIAL"}})
    live = read_cloudg(folder)
    assert len(live.resources) == 2
    assert live.accounts[0].failed == ["ec2", "s3"]
    rules = next(r.rules for r in live.resources if r.id == group) or []
    assert [(r.source, r.ports) for r in rules] == [("::/0", "22")]
