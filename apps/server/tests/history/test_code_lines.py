"""Which line of a file an edit's cost is put on."""

from decimal import Decimal

from stackweight.history.model import AttributeChange, Change, ChangeSide, Move, Step
from stackweight_server.history.code import lines_of_files

BEFORE = """\
resource "aws_instance" "api" {
  count         = var.servers
  instance_type = "t3.micro"
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "api"
  retention_in_days = 14
}
"""
AFTER = BEFORE.replace("= 14", "= 731")


def _change(*steps: Step) -> Change:
    side = ChangeSide(total_usd=Decimal(0), coverage=1, resources=2)
    return Change(
        before=side,
        after=side,
        delta_usd=Decimal(0),
        same_inputs=False,
        steps=list(steps),
        resources=[],
        summary="",
        match=Move(matched=2, renamed=0, only_before=0, only_after=0),
    )


def _step(name: str, usd: str, line: int, *edits: AttributeChange) -> Step:
    return Step(
        id=name,
        kind="add" if not edits else "change",
        label=name,
        title=name,
        address=f"aws_instance.{name}",
        why="",
        usd=Decimal(usd),
        file="main.tf",
        line=line,
        attributes=list(edits),
    )


def _marked(before: str, after: str, *steps: Step) -> dict[str, Decimal | None]:
    (file,) = lines_of_files({"main.tf": before}, {"main.tf": after}, _change(*steps)).files
    return {c.text.strip(): c.usd for h in file.hunks for c in h.lines if c.step_ids}


def test_an_edit_made_in_a_variable_never_takes_its_neighbours_line() -> None:
    """A third server came from another file; the line that changed here is the log's."""
    edit = AttributeChange(name="retention_in_days", before=14, after=731, file="main.tf", line=8)
    found = _marked(BEFORE, AFTER, _step("api-3", "362", 1), _step("logs", "9", 6, edit))
    assert found == {"retention_in_days = 731": Decimal(9)}


def test_an_edit_without_a_line_of_its_own_is_found_in_its_block() -> None:
    found = _marked(BEFORE, AFTER, _step("logs", "9", 6))
    assert found == {"retention_in_days = 731": Decimal(9)}


def test_a_yaml_document_goes_on_to_the_next_one() -> None:
    before = (
        "apiVersion: apps/v1\nkind: Deployment\nspec:\n  replicas: 2\n---\n"
        "apiVersion: v1\nkind: Service\nspec:\n  type: ClusterIP\n"
    )
    after = before.replace("ClusterIP", "LoadBalancer")
    assert _marked(before, after, _step("feed", "5", 1)) == {}
    assert _marked(before, after, _step("feed", "5", 6)) == {"type: LoadBalancer": Decimal(5)}
