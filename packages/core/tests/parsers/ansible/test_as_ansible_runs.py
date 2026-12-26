"""What a run of ``ansible-playbook`` does with variables, roles, includes and conditions.

Each expected value follows ``ansible-core`` 2.19: the order of ``VariableManager.get_vars``, how
roles and includes are loaded, and when a task runs.
"""

from __future__ import annotations

from pathlib import Path

import pytest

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
LATE = "- amazon.aws.s3_bucket: {name: z}\n"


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


@pytest.mark.parametrize(
    ("loop", "expected"),
    [
        ("with_nested: [[a, b], [1, 2]]", ["a-1", "a-2", "b-1", "b-2"]),
        ("with_cartesian: [a, ['{{ one }}']]", ["a-1"]),
        ("with_subelements: ['{{ apps }}', zones]", ["x-1", "x-2", "y-3"]),
        ("with_subelements: ['{{ apps }}', none, {skip_missing: true}]", []),
        ("with_together: [[a, b], [1, 2]]", ["a-1", "b-2"]),
        ("with_indexed_items: [a, b]", ["0-a", "1-b"]),
        ("loop: \"{{ ['a'] | product([1, 2]) }}\"", ["a-1", "a-2"]),
    ],
)
def test_loops_over_pairs(tmp_path: Path, loop: str, expected: list[str]) -> None:
    first = "item.0.name" if "subelements" in loop else "item.0"
    site = (
        "- hosts: localhost\n"
        "  vars: {one: 1, apps: [{name: x, zones: [1, 2]}, {name: y, zones: [3]}]}\n  tasks:\n"
        f"    - amazon.aws.s3_bucket: {{name: '{{{{ {first} }}}}-{{{{ item.1 }}}}'}}\n"
        f"      {loop}\n"
    )
    assert buckets(parse(tmp_path, {"site.yml": site})) == expected


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("start=1 end=3 format=web%02d", ["web01", "web02", "web03"]),
        ("count={{ n }}", ["1", "2"]),
        ("start=4 end=0 stride=-2", ["4", "2", "0"]),
        ("start=0 count=3 stride=2", ["0", "2", "4"]),
        ("2-6/2:db%d", ["db2", "db4", "db6"]),
        ("3", ["1", "2", "3"]),
    ],
)
def test_a_sequence(tmp_path: Path, written: str, expected: list[str]) -> None:
    task = "    - amazon.aws.s3_bucket: {name: '{{ item }}'}\n      with_sequence: " + written
    assert buckets(parse(tmp_path, {"site.yml": TASKS + task}, n=2)) == expected


@pytest.mark.parametrize(
    "loop",
    [
        "with_sequence: end=x",
        "with_sequence: end=3 format=%s",
        "with_sequence: start=1 end=2 by=1",
        "with_sequence: count=2 stride=0",
        "with_subelements: [1]",
        "with_subelements: ['{{ missing }}', a]",
        "with_nested: ['{{ missing }}', [1]]",
        "with_random_choice: [a, b]",
        "loop: 3",
    ],
)
def test_a_loop_that_is_not_known(tmp_path: Path, loop: str) -> None:
    task = f"    - amazon.aws.s3_bucket: {{name: b}}\n      {loop}\n"
    (only,) = parse(tmp_path, {"site.yml": TASKS + task}).resources
    assert only.address.endswith("[*]")


def test_the_results_of_a_loop_keep_their_items(tmp_path: Path) -> None:
    site = f"""\
{TASKS}    - amazon.aws.ec2_vpc_subnet: {{az: 'eu-west-1{{{{ item }}}}'}}
      loop: [a, b, c]
      when: item != 'a'
      register: made
    - amazon.aws.elb_application_lb:
        name: web
        subnets: >-
          {{{{ made.results | rejectattr('skipped', 'defined') | map(attribute='subnet.id') }}}}
    - amazon.aws.ec2_instance:
        name: one
        vpc_subnet_id: >-
          {{{{ (made.results | selectattr('item', 'equalto', 'c') | first).subnet.id }}}}
"""
    stack = parse(tmp_path, {"site.yml": site})
    subnets = [r.address for r in stack.resources if r.type == "aws_subnet"]
    targets = {
        r.type: [e.target for e in stack.edges if e.source == r.address] for r in stack.resources
    }
    assert targets["aws_lb"] == subnets and len(subnets) == 2
    assert targets["aws_instance"] == subnets[1:]
    server = next(r for r in stack.resources if r.type == "aws_instance")
    assert server.placement.zone.value == "eu-west-1c"
    balancer = next(r for r in stack.resources if r.type == "aws_lb")
    assert balancer.placement.zone.value == ["eu-west-1b", "eu-west-1c"]


def test_the_inventory_and_roles_next_to_the_folder_of_the_playbooks(tmp_path: Path) -> None:
    files = {
        "playbooks/site.yml": "- hosts: web\n  roles: [named]\n",
        "inventory/hosts": "[web]\nweb1\n",
        "inventory/group_vars/web.yml": "v: found\n",
        "roles/named/tasks/main.yml": MAKES,
        "roles/named/defaults/main.yml": "v: default\n",
    }
    parse(tmp_path, files)
    options = ParseOptions()
    stack = AnsibleParser().parse_root_with_files(tmp_path / "playbooks", tmp_path, options).stack
    assert buckets(stack) == ["found"] and stack.warnings == []
    files["playbooks/hosts"] = "[web]\nweb2\n"
    parse(tmp_path, files)
    stack = AnsibleParser().parse_root_with_files(tmp_path / "playbooks", tmp_path, options).stack
    assert buckets(stack) == ["default"]


@pytest.mark.parametrize(
    ("tasks", "expected"),
    [
        ("- {amazon.aws.s3_bucket: {name: a}, tags: never}", []),
        ("- {amazon.aws.s3_bucket: {name: a}, tags: [never, always]}", ["a"]),
        ("- {amazon.aws.s3_bucket: {name: a}, tags: 'infra, more'}", ["a"]),
        ("- {tags: [never], block: [{amazon.aws.s3_bucket: {name: a}}]}", []),
        ("- {amazon.aws.s3_bucket: {name: a}, check_mode: true}", []),
        ("- {check_mode: yes, block: [{amazon.aws.s3_bucket: {name: a}}]}", []),
        (
            "- {check_mode: yes, block: [{amazon.aws.s3_bucket: {name: a}, check_mode: no}]}",
            ["a"],
        ),
        ("- {amazon.aws.s3_bucket: {name: a}, when: not ansible_check_mode}", ["a"]),
        ("- meta: end_play\n- {amazon.aws.s3_bucket: {name: a}}", []),
        ("- {meta: end_host, when: env == 'dev'}\n- {amazon.aws.s3_bucket: {name: a}}", ["a"]),
        ("- {meta: end_play, when: other}\n- {amazon.aws.s3_bucket: {name: a}}", ["a"]),
        ("- meta: flush_handlers\n- {amazon.aws.s3_bucket: {name: a}}", ["a"]),
    ],
)
def test_what_does_not_run_makes_nothing(tmp_path: Path, tasks: str, expected: list[str]) -> None:
    site = "- hosts: localhost\n  vars: {env: prod}\n  tasks:\n" + "".join(
        f"    {line}\n" for line in tasks.splitlines()
    )
    assert buckets(parse(tmp_path, {"site.yml": site})) == expected


def test_a_role_that_ends_and_roles_that_never_run(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  roles: [{role: named, v: a}, {role: named, v: b, tags: never}]\n"
            "  tasks:\n    - {import_role: {name: named}, vars: {v: c}, tags: never}\n"
            "    - {include_role: {name: named}, vars: {v: d}}\n    - meta: end_play\n"
            "- hosts: localhost\n  tasks:\n    - amazon.aws.s3_bucket: {name: next}\n"
        ),
        "roles/named/tasks/main.yml": f"{MAKES}- meta: end_role\n{LATE}",
    }
    assert sorted(map(str, buckets(parse(tmp_path, files)))) == ["a", "d", "next"]


def test_an_imported_playbook_takes_conditions_and_variables(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- {import_playbook: more.yml, when: big | bool, vars: {v: given}}\n"
            "- {import_playbook: other.yml, tags: [never]}\n"
        ),
        "more.yml": f"- hosts: localhost\n  vars: {{v: own}}\n  tasks:\n    - {BUCKET}\n",
        "other.yml": "- hosts: localhost\n  tasks:\n    - amazon.aws.s3_bucket: {name: other}\n",
    }
    assert buckets(parse(tmp_path, files, big="yes")) == ["given"]
    assert buckets(parse(tmp_path, files, big="no")) == []


def test_prompts_and_lists_of_variable_files(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  vars_prompt:\n    - {name: env, default: prod}\n"
            "    - {name: asked, prompt: which}\n"
            "  vars_files: [first.yml, ['none.yml', '{{ kind }}-{{ env }}.yml', first.yml]]\n"
            "  tasks:\n    - " + BUCKET + "\n"
        ),
        "first.yml": "{kind: web, v: first}\n",
        "vars/web-prod.yml": "v: second\n",
    }
    stack = parse(tmp_path, files)
    assert buckets(stack) == ["second"] and stack.warnings == []


def test_a_cloud_module_in_a_handler_is_told(tmp_path: Path) -> None:
    files = {
        "site.yml": (
            "- hosts: localhost\n  roles: [named]\n  handlers:\n"
            "    - {name: h, amazon.aws.s3_bucket: {name: a}}\n    - {name: i, service: name=x}\n"
        ),
        "roles/named/handlers/main.yml": "- amazon.aws.ec2_instance: {name: b}\n",
    }
    stack = parse(tmp_path, files)
    assert stack.resources == []
    assert [w.what for w in stack.warnings] == ["amazon.aws.ec2_instance", "amazon.aws.s3_bucket"]


def test_a_play_with_a_misspelled_keyword_is_told(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"site.yml": PLAY.replace("tasks:", "task:")}, v="b")
    assert buckets(stack) == []
    (warning,) = stack.warnings
    assert (warning.code, warning.what) == ("ansible_play_key", "task of a play")


def test_task_files_that_import_each_other_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They double with every level: 20 levels would be a million task files."""
    monkeypatch.setattr("stackweight.parsers.ansible.tasks.MAX_INCLUDED_FILES", 50)
    site = "- hosts: web\n  tasks:\n    - import_tasks: t.yml\n"
    stack = parse(tmp_path, {"site.yml": site, "t.yml": "- import_tasks: t.yml\n" * 2})
    assert "more than 50 task files; the rest is not counted" in {w.message for w in stack.warnings}


def test_a_list_that_doubles_with_every_variable(tmp_path: Path) -> None:
    doubled = "".join(f"    l{i}: '{{{{ [l{i - 1}, l{i - 1}] }}}}'\n" for i in range(1, 40))
    site = f"- hosts: web\n  vars:\n    l0: [1, 2]\n{doubled}  tasks:\n    - {BUCKET}\n"
    stack = parse(tmp_path, {"site.yml": site.replace("{{ v }}", "{{ l39 | length }}")})
    (bucket,) = stack.resources
    assert "template blocked" in str(bucket.attributes["bucket"].reason)


def test_an_inventory_that_is_not_utf8_is_told(tmp_path: Path) -> None:
    (tmp_path / "inventory.ini").write_bytes("[web]\nweb1\n[web:vars]\nv = é\n".encode("latin-1"))
    stack = parse(tmp_path, {"site.yml": PLAY})
    (warning,) = [w for w in stack.warnings if w.code == "ansible_file_unreadable"]
    assert warning.origin is not None
    assert warning.origin.file == "inventory.ini"
