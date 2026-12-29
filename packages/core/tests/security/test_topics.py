"""What several scanners say about one resource counts once, and in doubt it counts twice."""

from __future__ import annotations

from typing import Any

import pytest

from stackweight.security.model import LiveFinding
from stackweight.security.topics import merged, topic


def _finding(tool: str, title: str, **more: Any) -> LiveFinding:
    said = {"severity": "medium", "code": f"{tool}-1", "resource": "arn:aws:s3:::b", **more}
    return LiveFinding.model_validate({"tool": tool, "title": title, **said})


def test_two_scanners_on_one_topic_are_one_finding_that_names_both() -> None:
    [one] = merged(
        [
            _finding("trivy", "Bucket does not have versioning enabled"),
            _finding("prowler", "Check if S3 buckets have object versioning", severity="high"),
        ]
    )
    assert (one.tool, one.severity) == ("prowler and trivy", "high")


@pytest.mark.parametrize(
    "other",
    [
        _finding("trivy", "Bucket does not have versioning enabled", resource="arn:aws:s3:::c"),
        _finding("prowler", "Versioning is suspended", code="prowler-2"),
        _finding("trivy", "Bucket has MFA delete disabled for versioning"),
        _finding("trivy", "Something else about the bucket"),
    ],
)
def test_what_may_be_something_else_stays(other: LiveFinding) -> None:
    first = _finding("prowler", "Check if S3 buckets have object versioning")
    assert merged([first, other]) == [first, other]


def test_encryption_at_rest_and_on_the_way_are_two_topics() -> None:
    rest = topic(_finding("a", "Ensure the volume is encrypted at rest"))
    way = topic(_finding("b", "Bucket policy should enforce encryption in transit"))
    assert rest != way
    assert None not in (rest, way)
