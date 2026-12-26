"""What a run of ``ansible-playbook`` does with variables, roles, includes and conditions.

Each expected value follows ``ansible-core`` 2.19: the order of ``VariableManager.get_vars``, how
roles and includes are loaded, and when a task runs.
"""

from __future__ import annotations

from pathlib import Path

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.base import ParseOptions


def parse(root: Path, files: dict[str, str], **extra: object) -> ParsedStack:
    """Write ``files`` and parse them, with ``extra`` as extra variables."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return AnsibleParser().parse(root, ParseOptions.model_validate({"extra_vars": extra}))


def buckets(stack: ParsedStack) -> list[object]:
    """The names of the buckets a stack makes, in the order of their addresses."""
    return [r.attributes["bucket"].value for r in stack.resources if r.type == "aws_s3_bucket"]


BUCKET = "amazon.aws.s3_bucket: {name: '{{ v }}'}"
PLAY = f"- hosts: web\n  tasks:\n    - {BUCKET}\n"


def test_group_variables_of_an_ini_inventory_are_literals(tmp_path: Path) -> None:
    inventory = (
        "[web]\nweb1\n[web:vars]\nregion=\"eu-west-1\"\nsizes=['small', 'big']\ncount = 2\n"
        "word = plain text\n"
    )
    task = (
        "- hosts: web\n  tasks:\n    - amazon.aws.ec2_instance:\n"
        "        {name: '{{ word }}', instance_type: '{{ sizes[1] }}', region: '{{ region }}',\n"
        "         count: '{{ count + 1 }}'}\n"
    )
    stack = parse(tmp_path, {"site.yml": task, "inventory.ini": inventory})
    assert len(stack.resources) == 3
    server = stack.resources[0]
    assert server.attributes["instance_type"].value == "big"
    assert server.attributes["tags"].value == {"Name": "plain text"}
    assert server.placement.region.value == "eu-west-1"
