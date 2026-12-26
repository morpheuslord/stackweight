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


TASKS = "- hosts: localhost\n  tasks:\n"
MAKES = "- {" + BUCKET + "}\n"


def test_the_variables_of_a_role_are_seen_by_the_whole_play(tmp_path: Path) -> None:
    files = {
        "site.yml": "- hosts: localhost\n  roles: [named]\n  tasks:\n    - " + BUCKET + "\n",
        "roles/named/tasks/main.yml": "[]\n",
        "roles/named/defaults/main.yml": "v: defaults\n",
    }
    assert buckets(parse(tmp_path, files)) == ["defaults"]
    files["roles/named/vars/main.yml"] = "v: vars\n"
    assert buckets(parse(tmp_path, files)) == ["vars"]
    files["site.yml"] = (
        "- hosts: localhost\n  tasks:\n    - import_role: {name: named}\n    - " + BUCKET + "\n"
    )
    assert buckets(parse(tmp_path, files)) == ["vars"]


def test_an_included_role_keeps_its_variables_unless_it_is_public(tmp_path: Path) -> None:
    site = f"{TASKS}    - include_role: {{name: named%s}}\n    - {BUCKET}\n"
    files = {
        "site.yml": site % "",
        "roles/named/tasks/main.yml": "[]\n",
        "roles/named/defaults/main.yml": "v: defaults\n",
        "group_vars/all.yml": "v: group\n",
    }
    assert buckets(parse(tmp_path, files)) == ["group"]
    files["site.yml"] = site % ", public: true"
    files["group_vars/all.yml"] = "{}\n"
    assert buckets(parse(tmp_path, files)) == ["defaults"]


def test_a_role_runs_again_for_other_parameters(tmp_path: Path) -> None:
    roles = ("v: a", "v: b", "v: a", "vars: {v: c}")
    listed = "".join(f"    - {{role: named, {given}}}\n" for given in roles)
    files = {
        "site.yml": f"- hosts: localhost\n  roles:\n{listed}",
        "roles/named/tasks/main.yml": MAKES,
    }
    assert sorted(map(str, buckets(parse(tmp_path, files)))) == ["a", "b", "c"]
    files["roles/named/meta/main.yml"] = "allow_duplicates: true\n"
    assert sorted(map(str, buckets(parse(tmp_path, files)))) == ["a", "a", "b", "c"]


def test_a_dependency_takes_parameters_and_conditions_from_the_role_that_needs_it(
    tmp_path: Path,
) -> None:
    files = {
        "site.yml": "- hosts: localhost\n  roles: [{role: outer, v: param, when: go}]\n",
        "roles/outer/meta/main.yml": "dependencies: [named]\n",
        "roles/outer/vars/main.yml": "w: outer\n",
        "roles/outer/tasks/main.yml": "- amazon.aws.s3_bucket: {name: '{{ d }}'}\n",
        "roles/named/defaults/main.yml": "{d: dep, v: own, w: own}\n",
        "roles/named/tasks/main.yml": "- amazon.aws.s3_bucket: {name: '{{ v }}-{{ w }}'}\n",
    }
    assert sorted(map(str, buckets(parse(tmp_path, files, go=True)))) == ["dep", "param-outer"]
    assert buckets(parse(tmp_path, files, go=False)) == []


def test_an_include_runs_once_for_each_item(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            f"{TASKS}    - include_role: {{name: named}}\n"
            "      vars: {v: 'role-{{ item }}'}\n      loop: [a, b]\n      when: item != 'b'\n"
            "    - include_tasks: more.yml\n      loop: '{{ names }}'\n"
            "      loop_control: {loop_var: v, index_var: n}\n      when: v != 'c'\n"
        ),
        "more.yml": "- amazon.aws.s3_bucket: {name: '{{ v }}-{{ n }}'}\n",
        "roles/named/tasks/main.yml": MAKES,
    }
    stack = parse(tmp_path, files, names=["c", "d", "e"])
    assert sorted(map(str, buckets(stack))) == ["d-1", "e-2", "role-a"]
    unknown = parse(tmp_path, files)
    assert [w.code for w in unknown.warnings] == ["ansible_task_skipped"]
    assert len(unknown.resources) == 2


def test_parameters_of_an_include_win_over_facts_and_those_of_an_import_do_not(
    tmp_path: Path,
) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  tasks:\n    - set_fact: {v: fact}\n"
            "    - include_tasks: more.yml\n      vars: {v: include}\n"
            "    - import_tasks: more.yml\n      vars: {v: import}\n"
            "    - include_vars: read.yml\n    - " + BUCKET + "\n"
        ),
        "more.yml": "- amazon.aws.s3_bucket: {name: '{{ v }}'}\n",
        "read.yml": "v: read\n",
    }
    assert sorted(map(str, buckets(parse(tmp_path, files)))) == ["fact", "fact", "include"]


def test_a_role_with_other_files(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  tasks:\n"
            "    - include_role: {name: named, tasks_from: other, vars_from: big.yml}\n"
            "    - import_role: {name: named, defaults_from: small}\n"
            "    - include_role: {name: '{{ which }}', tasks_from: '{{ file }}'}\n"
        ),
        "roles/named/tasks/main.yml": MAKES,
        "roles/named/tasks/other.yml": "- amazon.aws.s3_bucket: {name: 'other-{{ v }}'}\n",
        "roles/named/vars/big.yml": "v: big\n",
        "roles/named/defaults/small.yml": "v: small\n",
    }
    stack = parse(tmp_path, files, which="named", file="main")
    assert sorted(map(str, buckets(stack))) == ["other-big", "small"]
    assert "ansible_role_skipped" in [w.code for w in stack.warnings]


def test_a_list_that_grows_in_a_loop(tmp_path: Path) -> None:
    site = (
        f"{TASKS}    - set_fact:\n"
        "        names: \"{{ names | default([]) + ['b' ~ item] }}\"\n      loop: [1, 2, 3]\n"
        "    - amazon.aws.s3_bucket: {name: '{{ item }}'}\n      loop: '{{ names }}'\n"
    )
    assert buckets(parse(tmp_path, {"site.yml": site})) == ["b1", "b2", "b3"]


def test_include_vars_reads_every_item_and_keeps_a_name(tmp_path: Path) -> None:
    site = (
        "- hosts: localhost\n  tasks:\n"
        "    - include_vars: '{{ item }}'\n      loop: [one.yml, two.yml]\n"
        "    - include_vars: {file: one.yml, name: held}\n"
        "    - amazon.aws.s3_bucket: {name: '{{ v }}-{{ held.v }}'}\n"
    )
    files = {"site.yml": site, "vars/one.yml": "v: one\n", "vars/two.yml": "v: two\n"}
    assert buckets(parse(tmp_path, files)) == ["two-one"]


def test_includes_without_end_stop(tmp_path: Path) -> None:
    more = "- include_tasks: more.yml\n  loop: '{{ range(1000) | list }}'\n"
    files = {"site.yml": f"{TASKS}    - include_tasks: more.yml\n", "more.yml": more}
    stack = parse(tmp_path, files)
    assert "ansible_tasks_missing" in [w.code for w in stack.warnings]


def test_a_templated_role_name(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  tasks:\n    - include_role: {name: '{{ item }}'}\n"
            "      loop: [one, two, one]\n"
        ),
        "roles/one/tasks/main.yml": "- amazon.aws.s3_bucket: {name: a}\n",
        "roles/two/tasks/main.yml": "- amazon.aws.s3_bucket: {name: b}\n",
        "roles/three/tasks/main.yml": "- amazon.aws.s3_bucket: {name: c}\n",
    }
    stack = parse(tmp_path, files)
    assert sorted(map(str, buckets(stack))) == ["a", "a", "b"]
    assert stack.warnings == []


def test_included_files_are_also_looked_for_from_the_playbook_and_the_role(tmp_path: Path) -> None:
    files = {
        "play/site.yml": (
            "- hosts: localhost\n  roles: [one]\n  tasks:\n    - import_tasks: tasks/first.yml\n"
        ),
        "play/tasks/first.yml": "- include_tasks: tasks/sub/second.yml\n",
        "play/tasks/sub/second.yml": "- amazon.aws.s3_bucket: {name: play}\n",
        "roles/one/tasks/main.yml": "- include_tasks: sub/first.yml\n",
        "roles/one/tasks/sub/first.yml": "- import_tasks: second.yml\n",
        "roles/one/tasks/second.yml": "- amazon.aws.s3_bucket: {name: role}\n",
    }
    stack = parse(tmp_path, files)
    assert sorted(map(str, buckets(stack))) == ["play", "role"]
    assert stack.warnings == []
