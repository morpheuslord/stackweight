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


def test_group_vars_files_win_over_the_groups_of_the_inventory(tmp_path: Path) -> None:
    files = {"site.yml": PLAY, "inventory/hosts": "[web]\nweb1\n[web:vars]\nv=inventory-web\n"}
    assert buckets(parse(tmp_path, files)) == ["inventory-web"]
    files["inventory/group_vars/all.yml"] = "v: beside-all\n"
    assert buckets(parse(tmp_path, files)) == ["beside-all"]
    files["group_vars/all.yml"] = "v: files-all\n"
    assert buckets(parse(tmp_path, files)) == ["files-all"]
    files["inventory/group_vars/web.yml"] = "v: beside-web\n"
    assert buckets(parse(tmp_path, files)) == ["beside-web"]


def test_group_vars_next_to_a_playbook_in_a_folder(tmp_path: Path) -> None:
    files = {
        "playbooks/site.yml": "- import_playbook: more/web.yml\n",
        "playbooks/more/web.yml": PLAY,
        "playbooks/group_vars/all.yml": "v: playbooks\n",
        "playbooks/more/group_vars/all.yml": "v: not-read\n",
        "inventory": "[web]\nweb1\n",
    }
    assert buckets(parse(tmp_path, files)) == ["playbooks"]


def test_a_folder_of_group_vars_hides_the_file_of_the_same_name(tmp_path: Path) -> None:
    files = {
        "site.yml": PLAY,
        "group_vars/all.yml": "v: file\n",
        "group_vars/all/main.yml": "v: folder\n",
        "inventory": "[web]\nweb1\n",
    }
    assert buckets(parse(tmp_path, files)) == ["folder"]
