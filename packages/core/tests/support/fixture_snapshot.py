"""Build the fixture price snapshot for the aws_dating_app stack.

The rows hold made-up prices for tests (every SKU starts with ``FIXTURE-``). The snapshot is
written with a fixed creation time so its snapshot id, and the golden estimate that records
it, stay the same from run to run.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from stackweight.pricing.snapshot_file import read_row_lines, write_snapshot

FIXTURES = Path(__file__).parents[1] / "fixtures"
DATING_APP_ROWS = FIXTURES / "pricing" / "snapshots" / "aws_dating_app.rows.jsonl"
DATING_APP_USAGE = FIXTURES / "usage" / "aws_dating_app.yaml"
DATING_APP_STACK = FIXTURES / "stacks" / "terraform" / "aws_dating_app"
CREATED_AT = datetime(2026, 12, 1, tzinfo=UTC)
SOURCE = "fixture: made-up prices for tests"


def dating_app_snapshot(directory: Path) -> Path:
    """Write the fixture snapshot into ``directory`` and return its path."""
    path = directory / "aws-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(DATING_APP_ROWS),
        path,
        provider="aws",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path


TEST_STACK_ROWS = FIXTURES / "pricing" / "snapshots" / "aws_test_stack.rows.jsonl"
TEST_STACK_TERRAFORM = FIXTURES / "stacks" / "terraform" / "aws_test_stack"
TEST_STACK_ANSIBLE = FIXTURES / "stacks" / "ansible" / "aws_test_stack"


def parity_snapshot(directory: Path) -> Path:
    """Write the ap-south-1 fixture snapshot for the aws_test_stack pair into ``directory``."""
    path = directory / "aws-test-stack-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(TEST_STACK_ROWS),
        path,
        provider="aws",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path
