"""Every figure the simulation uses names where it comes from."""

from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from stackweight.timeline.facts import FACTS, Fact, fact, facts_table

PAGE = Path(__file__).parents[4] / "docs" / "reference" / "load-model.md"
BEGIN, END = "<!-- facts: begin -->", "<!-- facts: end -->"

OFFICIAL = (
    "docs.aws.amazon.com",
    "aws.amazon.com",
    "learn.microsoft.com",
    "docs.cloud.google.com",
    "cloud.google.com",
    "github.com",
    "kubernetes.io",
    "docs.kernel.org",
)
_THEIR_OWN = (
    "/kubernetes/",
    "/kubernetes-sigs/",
    "/kedacore/",
    "/knative/",
    "/MicrosoftDocs/",
    "/googleapis/",
    "/hashicorp/terraform-provider-",
)
"""Where Kubernetes, Microsoft, Google and the makers of Terraform's providers keep their pages."""


@pytest.mark.parametrize("found", FACTS.values(), ids=lambda f: f.id)
def test_a_fact_has_a_source_or_says_it_is_assumed(found: Fact) -> None:
    assert found.what
    if found.basis == "assumed":
        assert found.note, "an assumption says why"
        return
    assert found.url is not None
    parts = urlsplit(found.url)
    assert parts.scheme == "https"
    assert parts.netloc in OFFICIAL or parts.netloc.endswith(".kubernetes.io"), parts.netloc
    if parts.netloc == "github.com":
        assert parts.path.startswith(_THEIR_OWN)
    assert found.read is not None
    assert found.read <= date(2027, 1, 1)
    if found.basis == "derived":
        assert found.note, "a derived figure says how"


def test_an_unknown_fact_is_an_error() -> None:
    with pytest.raises(KeyError):
        fact("nothing.here")


def test_the_reference_page_lists_every_fact(request: pytest.FixtureRequest) -> None:
    text = PAGE.read_text(encoding="utf-8")
    before, rest = text.split(BEGIN)
    _, after = rest.split(END)
    current = f"{before}{BEGIN}\n{facts_table()}{END}{after}"
    if request.config.getoption("--update-golden"):
        PAGE.write_text(current, encoding="utf-8")
    assert text == current or PAGE.read_text(encoding="utf-8") == current
