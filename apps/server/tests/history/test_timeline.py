"""The load over time, worked out, stored and limited on the server."""

import time
from typing import Any

from server_support.history import LOAD, Repo, code, run_jobs, server

SPIKE = {"kind": "spike", "to": 8, "at": "10m", "rise": "1m", "hold": "20m", "duration": "1h"}


async def test_a_profile_gives_a_timeline(repo: Repo) -> None:
    scan = await repo.commit(code(server()), load_yaml=LOAD)
    url = f"/api/v1/scans/{scan['id']}/evaluate"
    plain = await repo.send("POST", url, {})
    assert plain.json()["timeline"] is None
    spike = await repo.send("POST", url, {"load_inputs": {"load_profile": SPIKE}})
    assert spike.status_code == 200, spike.text
    timeline: dict[str, Any] = spike.json()["timeline"]
    assert timeline["profile"]["kind"] == "spike"
    assert timeline["times_s"][-1] < 3600
    # The same scan with the same profile is not worked out again.
    again = await repo.send("POST", url, {"load_inputs": {"load_profile": SPIKE}})
    assert again.json()["timeline"] == timeline
    assert again.json()["input_hash"] == spike.json()["input_hash"]
    assert spike.json()["input_hash"] != plain.json()["input_hash"]


async def test_a_saved_scenario_keeps_its_timeline(repo: Repo) -> None:
    scan = await repo.commit(code(server()), load_yaml=LOAD)
    made = await repo.send(
        "POST",
        f"/api/v1/scans/{scan['id']}/scenarios",
        {"name": "Launch", "spec": {"load_inputs": {"load_profile": SPIKE}}},
    )
    assert made.status_code == 201, made.text
    done = await repo.send("POST", f"/api/v1/scenarios/{made.json()['id']}/evaluate")
    assert done.status_code == 200, done.text
    stored = await repo.get(f"/api/v1/evaluations/{done.json()['evaluation_id']}")
    assert stored["timeline"] == done.json()["timeline"]
    assert stored["timeline"]["profile"]["kind"] == "spike"
    await run_jobs(repo.app)


async def test_profiles_that_are_too_long_or_wrong_are_refused(repo: Repo) -> None:
    scan = await repo.commit(code(server()), load_yaml=LOAD)
    url = f"/api/v1/scans/{scan['id']}/evaluate"
    wrong: list[dict[str, Any]] = [
        {"kind": "day", "duration": "60d"},
        {"kind": "spike"},
        {"kind": "steady", "step": "1ms"},
        {"kind": "points", "points": [[i, 1] for i in range(20_001)]},
        {**SPIKE, "events": [{"target": "aws_instance.api", "at": 0}] * 51},
    ]
    for profile in wrong:
        refused = await repo.send("POST", url, {"load_inputs": {"load_profile": profile}})
        assert refused.status_code == 422, profile["kind"]
    unknown = {**SPIKE, "per_action": {"dance": {"kind": "steady"}}}
    refused = await repo.send("POST", url, {"load_inputs": {"load_profile": unknown}})
    assert refused.status_code == 409


async def test_the_finest_profile_still_ends(repo: Repo) -> None:
    scan = await repo.commit(code(server()), load_yaml=LOAD)
    started = time.monotonic()
    longest = {"kind": "week", "peak": 3, "duration": "31d", "step": "100ms"}
    answer = await repo.send(
        "POST",
        f"/api/v1/scans/{scan['id']}/evaluate",
        {"load_inputs": {"load_profile": longest}},
    )
    assert answer.status_code == 200, answer.text
    assert time.monotonic() - started < 60
    assert len(answer.content) < 20_000_000
