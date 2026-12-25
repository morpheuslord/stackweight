"""A project with prices and somebody who pushes to it."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.history import Repo, make_repo, set_prices
from server_support.world import build_project_world


@pytest.fixture
def settings_overrides() -> dict[str, object]:
    """Evaluate in threads, so tests start no processes."""
    return {"eval_processes": False, "agent_submissions_per_hour": 500, "changes_per_hour": 500}


@pytest.fixture
async def repo(app: FastAPI, tmp_path: Path) -> Repo:
    """The project of the test world, with made-up prices."""
    world = await build_project_world(app)
    set_prices(app)
    return await make_repo(app, world, tmp_path)
