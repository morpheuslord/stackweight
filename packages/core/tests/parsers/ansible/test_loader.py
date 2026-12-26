"""Ansible project loader: playbooks, blocks, roles, inventory and vault markers."""

from pathlib import Path

from stackweight.parsers.ansible.inventory import expand_host_pattern
from stackweight.parsers.ansible.loader import load_project, load_vars_file
from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.base import ParseOptions
from stackweight.yamlsafe import VaultValue

KNOWN = {"amazon.aws.ec2_instance", "amazon.aws.ec2_vpc_net", "google.cloud.gcp_compute_network"}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


SITE = """\
- name: Provision
  hosts: localhost
  vars:
    env: prod
  vars_files:
    - vars/common.yml
  pre_tasks:
    - name: Say hi
      debug: msg=hi
  tasks:
    - name: Create VPC
      ec2_vpc_net:
        name: "{{ env }}-vpc"
        cidr_block: 10.0.0.0/16
      register: vpc
    - name: Instances
      amazon.aws.ec2_instance: name=web instance_type=t3.micro
      loop: [a, b]
      loop_control:
        loop_var: host
        index_var: idx
  post_tasks:
    - command: echo done
"""


def test_loads_playbook_plays_and_tasks(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", SITE)
    project = load_project(tmp_path, known_modules=KNOWN)
    assert [b.path for b in project.playbooks] == ["site.yml"]
    play = project.playbooks[0].plays[0]
    assert play.hosts == "localhost" and play.vars == {"env": "prod"}
    assert play.vars_files == ["vars/common.yml"]
    assert [(t.section, t.module) for t in play.tasks] == [
        ("pre_tasks", "ansible.builtin.debug"),
        ("tasks", "amazon.aws.ec2_vpc_net"),
        ("tasks", "amazon.aws.ec2_instance"),
        ("post_tasks", "ansible.builtin.command"),
    ]
    debug, vpc, inst, cmd = play.tasks
    assert debug.args == {"msg": "hi"}
    assert vpc.register_as == "vpc" and vpc.args["cidr_block"] == "10.0.0.0/16"
    assert vpc.origin.file == "site.yml" and vpc.origin.line == 11
    assert inst.args == {"name": "web", "instance_type": "t3.micro"}
    assert (inst.loop, inst.loop_kind, inst.loop_var, inst.index_var) == (
        ["a", "b"],
        "loop",
        "host",
        "idx",
    )
    assert cmd.args == {"_raw_params": "echo done"}
    assert "site.yml" in project.files_parsed


def test_flattens_blocks_with_block_vars(tmp_path: Path) -> None:
    write(
        tmp_path / "site.yml",
        """\
- hosts: localhost
  module_defaults:
    group/aws: {region: eu-west-1}
  tasks:
    - block:
        - name: inner
          block:
            - name: deep
              ec2_vpc_net: {name: x}
              vars: {t: 1}
              when: c
          vars: {b: inner}
          when: [b]
      rescue:
        - name: never
          debug: msg=x
      always:
        - name: always
          debug: msg=y
      vars: {a: outer, b: outer}
      when: a
      module_defaults:
        amazon.aws.ec2_vpc_net: {tags: {x: y}}
""",
    )
    play = load_project(tmp_path, known_modules=KNOWN).playbooks[0].plays[0]
    assert [t.name for t in play.tasks] == ["deep", "always"]
    deep = play.tasks[0]
    assert deep.block_vars == {"a": "outer", "b": "inner"}
    assert deep.vars == {"t": 1}
    assert deep.when == ["a", "b", "c"]
    assert deep.module_defaults == {
        "group/aws": {"region": "eu-west-1"},
        "amazon.aws.ec2_vpc_net": {"tags": {"x": "y"}},
    }


def test_role_tasks_defaults_vars_loaded(tmp_path: Path) -> None:
    write(
        tmp_path / "site.yml",
        "- hosts: localhost\n  roles:\n    - network\n    - role: app\n      size: 3\n"
        "  tasks:\n    - include_role: name=extra\n",
    )
    write(tmp_path / "roles/network/defaults/main.yml", "cidr: 10.0.0.0/16\n")
    write(tmp_path / "roles/network/vars/main.yml", "name: net\n")
    write(
        tmp_path / "roles/network/tasks/main.yml",
        "- name: vpc\n  ec2_vpc_net: name={{ name }}\n"
        "- import_tasks: subnets.yml\n  vars: {z: 1}\n",
    )
    write(tmp_path / "roles/network/tasks/subnets.yml", "- name: subnet\n  debug: msg=s\n")
    write(tmp_path / "roles/network/meta/main.yml", "dependencies:\n  - role: base\n")
    write(tmp_path / "roles/base/tasks/main.yml", "- debug: msg=base\n")
    write(tmp_path / "roles/app/tasks/main.yaml", "- debug: msg=app\n")
    write(tmp_path / "roles/extra/defaults/main/a.yml", "e: 1\n")
    project = load_project(tmp_path, known_modules=KNOWN)
    play = project.playbooks[0].plays[0]
    assert [r.name for r in play.roles] == ["network", "app"]
    assert play.roles[1].params == {"size": 3}
    network = project.roles["network"]
    assert network.defaults == {"cidr": "10.0.0.0/16"} and network.vars == {"name": "net"}
    assert [t.name for t in network.tasks] == ["vpc", "subnet"]
    assert network.tasks[1].block_vars == {"z": 1}
    assert network.tasks[1].origin.file == "roles/network/tasks/subnets.yml"
    assert {t.role for t in network.tasks} == {"network"}
    assert [d.name for d in network.dependencies] == ["base"]
    assert set(project.roles) == {"network", "app", "base", "extra"}
    assert project.roles["extra"].defaults == {"e": 1}


def test_missing_role_warns(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: all\n  roles: [geerlingguy.docker]\n")
    project = load_project(tmp_path)
    assert [w.code for w in project.warnings] == ["ansible_role_missing"]


def test_ini_inventory_groups_and_children(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: web\n  tasks: []\n")
    write(
        tmp_path / "inventory.ini",
        """\
bastion ansible_host=1.2.3.4
[web]
web[01:02] port=8080 debug=True
[db]
db1 note="two words"
[prod:children]
web
db
[prod:vars]
env=prod
[bad section
oops
""",
    )
    inv = load_project(tmp_path).inventory
    assert list(inv.hosts) == ["bastion", "web01", "web02", "db1"]
    assert inv.hosts["web01"] == {"port": 8080, "debug": True}
    assert inv.hosts["db1"] == {"note": "two words"}
    assert inv.groups["prod"].children == ["web", "db"]
    assert inv.groups["prod"].vars == {"env": "prod"}
    assert inv.groups["ungrouped"].hosts == ["bastion"]
    assert set(inv.groups["all"].children) >= {"web", "db", "prod"}


def test_ini_inventory_bad_lines_warn(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: all\n  tasks: []\n")
    write(
        tmp_path / "hosts",
        '[web]\nh1 "unbalanced\nh2 novalue\nweb[0:99999]\n[web:vars]\njustakey\n[x]]\nh3\n',
    )
    project = load_project(tmp_path)
    messages = [w.message for w in project.warnings if w.code == "ansible_inventory_line"]
    assert len(messages) == 5
    assert "h3" not in project.inventory.hosts


def test_host_ranges() -> None:
    assert expand_host_pattern("db-[a:c]") == ["db-a", "db-b", "db-c"]
    assert expand_host_pattern("w[1:5:2]") == ["w1", "w3", "w5"]
    assert expand_host_pattern("x[1:a]") == ["x[1:a]"]
    assert expand_host_pattern("x[1:2:0]") == ["x[1:2:0]"]
    assert expand_host_pattern("r[0:40]c[0:40]") is None


def test_yaml_inventory(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: web\n  tasks: []\n")
    write(
        tmp_path / "ansible.cfg",
        "[defaults]\ninventory = inv/hosts.yml\nroles_path = shared_roles\n",
    )
    write(
        tmp_path / "inv/hosts.yml",
        """\
all:
  vars: {region: eu-west-1}
  children:
    web:
      hosts:
        web1: {size: small}
        web2:
      vars: {tier: front}
    empty:
""",
    )
    write(tmp_path / "inv/group_vars/web.yml", "from_inventory: 1\n")
    write(tmp_path / "group_vars/web/main.yml", "from_playbook: 2\n")
    project = load_project(tmp_path)
    inv = project.inventory
    assert inv.hosts == {"web1": {"size": "small"}, "web2": {}}
    assert inv.groups["all"].vars == {"region": "eu-west-1"}
    assert inv.groups["web"].vars == {"tier": "front"}
    assert "empty" in inv.groups
    assert project.inventory_vars.group_vars["web"] == {"from_inventory": 1}
    assert project.group_vars["web"] == {"from_playbook": 2}
    assert "ansible.cfg" in project.files_parsed


def test_inventory_directory_and_host_vars(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: all\n  tasks: []\n")
    write(tmp_path / "inventory/hosts.ini", "[web]\nw1\n")
    write(tmp_path / "inventory/extra.yaml", "all:\n  hosts:\n    w2:\n")
    write(tmp_path / "inventory/notes.txt", "ignored")
    write(tmp_path / "host_vars/w1.yml", "size: big\n")
    project = load_project(tmp_path)
    assert list(project.inventory.hosts) == ["w2", "w1"]
    assert project.host_vars == {"w1": {"size": "big"}}


def test_vault_file_values_are_vault_markers(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: localhost\n  tasks: []\n")
    write(
        tmp_path / "group_vars/all/vars.yml",
        "db_user: app\ndb_password: !vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162\n"
        "token: \"$ANSIBLE_VAULT;1.1;AES256\\n3031\"\nlist: [ok, '$ANSIBLE_VAULT;1.1']\n",
    )
    write(tmp_path / "group_vars/all/vault.yml", "$ANSIBLE_VAULT;1.1;AES256\n61626364\n")
    project = load_project(tmp_path)
    all_vars = project.group_vars["all"]
    assert all_vars["db_user"] == "app"
    assert isinstance(all_vars["db_password"], VaultValue)
    assert isinstance(all_vars["token"], VaultValue)
    assert isinstance(all_vars["list"][1], VaultValue)
    assert project.vault_files == ["group_vars/all/vault.yml"]
    assert [w.code for w in project.warnings] == ["ansible_vault_file"]


def test_import_playbook_followed_inside_root_only(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    write(root / "site.yml", "- import_playbook: vpc.yml\n- import_playbook: ../evil.yml\n")
    write(root / "vpc.yml", "- hosts: localhost\n  tasks:\n    - ec2_vpc_net: name=a\n")
    write(tmp_path / "evil.yml", "- hosts: localhost\n  tasks:\n    - ec2_vpc_net: name=b\n")
    project = load_project(root, known_modules=KNOWN)
    assert [b.path for b in project.playbooks] == ["site.yml"]
    plays = project.playbooks[0].plays
    assert [p.origin.file for p in plays] == ["vpc.yml"]
    assert [w.code for w in project.warnings] == ["ansible_outside_stack"]


def test_import_playbook_cycles_and_templates_are_skipped(tmp_path: Path) -> None:
    write(tmp_path / "a.yml", "- import_playbook: b.yml\n- import_playbook: '{{ x }}.yml'\n")
    write(tmp_path / "b.yml", "- import_playbook: a.yml\n- import_playbook: notes.yml\n")
    write(tmp_path / "notes.yml", "key: value\n")
    project = load_project(tmp_path)
    codes = sorted(w.code for w in project.warnings)
    assert codes == ["ansible_import_skipped"] * 3


def test_stack_root_limits_reads(tmp_path: Path) -> None:
    write(
        tmp_path / "deploy/site.yml",
        "- hosts: localhost\n  tasks:\n    - import_tasks: ../common/t.yml\n",
    )
    write(tmp_path / "common/t.yml", "- name: shared\n  debug: msg=x\n")
    project = load_project(tmp_path / "deploy", stack_root=tmp_path)
    assert project.root == "deploy"
    assert [b.path for b in project.playbooks] == ["deploy/site.yml"]
    task = project.playbooks[0].plays[0].tasks[0]
    assert task.name == "shared" and task.origin.file == "common/t.yml"


def test_short_names_resolve_through_collections(tmp_path: Path) -> None:
    write(
        tmp_path / "site.yml",
        """\
- hosts: localhost
  collections: [google.cloud]
  tasks:
    - gcp_compute_network: {name: n}
    - ec2_instance: {name: i}
    - ansible.legacy.copy: {src: a, dest: b}
    - mystery_module: {x: 1}
    - action: ec2_vpc_net name=v
    - local_action:
        module: debug
        msg: hi
""",
    )
    tasks = load_project(tmp_path, known_modules=KNOWN).playbooks[0].plays[0].tasks
    assert [t.module for t in tasks] == [
        "google.cloud.gcp_compute_network",
        "amazon.aws.ec2_instance",
        "ansible.builtin.copy",
        "mystery_module",
        "amazon.aws.ec2_vpc_net",
        "ansible.builtin.debug",
    ]
    assert tasks[5].args == {"msg": "hi"}
    assert tasks[4].args == {"name": "v"}


def test_unreadable_tasks_and_files_warn(tmp_path: Path) -> None:
    write(
        tmp_path / "site.yml",
        """\
- hosts: [web, db]
  tasks:
    - name: two modules
      debug: msg=a
      copy: src=a dest=b
    - just a string
    - include_tasks: "{{ file }}.yml"
    - include_tasks: missing.yml
    - include_tasks:
        file: other.yml
      loop: [1, 2]
  post_tasks: notalist
""",
    )
    write(tmp_path / "other.yml", "- debug: msg=o\n")
    write(tmp_path / "broken.yml", "a: [\n")
    write(tmp_path / "latin.yml", "")
    (tmp_path / "latin.yml").write_bytes(b"- hosts: \xff\n")
    project = load_project(tmp_path)
    play = project.playbooks[0].plays[0]
    assert play.hosts == "web,db"
    assert [t.module for t in play.tasks] == ["include_tasks"]
    assert [t.module for t in play.tasks[0].included or ()] == ["ansible.builtin.debug"]
    codes = sorted(w.code for w in project.warnings)
    assert codes == [
        "ansible_file_unreadable",
        "ansible_task_skipped",
        "ansible_task_skipped",
        "ansible_task_skipped",
        "ansible_tasks_missing",
        "ansible_tasks_missing",
        "ansible_yaml_error",
    ]


def test_load_vars_file(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- hosts: localhost\n  tasks: []\n")
    write(tmp_path / "vars/prod.yml", "size: 3\n")
    write(tmp_path / "vars/list.yml", "- 1\n")
    project = load_project(tmp_path)
    assert load_vars_file(project, tmp_path, "vars/prod.yml") == {"size": 3}
    assert load_vars_file(project, tmp_path, "vars/prod.yml") == {"size": 3}
    assert load_vars_file(project, tmp_path, "vars/list.yml") is None
    assert load_vars_file(project, tmp_path, "../etc/passwd") is None
    assert "vars/prod.yml" in project.files_parsed


def test_names_that_yaml_reads_as_numbers(tmp_path: Path) -> None:
    task = "    - amazon.aws.ec2_instance: {name: web, tags: {80: '{{ ports[80] }}'}}\n"
    site = "- hosts: localhost\n  vars: {7: a, true: b}\n  tasks:\n" + task
    write(tmp_path / "site.yml", site + "      when: ports[443] == 'https'\n")
    secrets = "passwords: {1: Fixture7x9Q}\n2: {password: Fixture7x9Q}\n"
    write(tmp_path / "group_vars/all.yml", "ports: {80: http, 443: https}\n" + secrets)
    project = load_project(tmp_path, known_modules=KNOWN)
    assert project.playbooks[0].plays[0].vars == {"7": "a", "True": "b"}

    stack = AnsibleParser().parse(tmp_path, ParseOptions())
    assert not stack.warnings
    (server,) = stack.resources
    assert server.attributes["tags"].value == {"Name": "web", "80": "http"}
    assert "Fixture7x9Q" not in stack.model_dump_json()


def test_a_loop_over_a_map_of_ports(tmp_path: Path) -> None:
    write(
        tmp_path / "site.yml",
        "- hosts: localhost\n  vars: {ports: {80: 1, 443: 2}}\n  tasks:\n"
        "    - amazon.aws.ec2_instance: {name: 'web{{ item.key + 1 }}'}\n"
        "      loop: '{{ ports | dict2items }}'\n",
    )
    stack = AnsibleParser().parse(tmp_path, ParseOptions())
    names = [r.attributes["tags"].value for r in stack.resources]
    assert names == [{"Name": "web81"}, {"Name": "web444"}]


def test_lists_that_are_none(tmp_path: Path) -> None:
    write(tmp_path / "site.yml", "- {hosts: all, roles: 5, collections: true, tasks: 1.5}\n")
    write(tmp_path / "roles/web/meta/main.yml", "dependencies: 5\n")
    write(tmp_path / "roles/web/tasks/main.yml", "- debug: {msg: a}\n")
    write(tmp_path / "other.yml", "- {hosts: all, roles: [web]}\n")
    project = load_project(tmp_path, known_modules=KNOWN)
    assert project.roles["web"].dependencies == []
