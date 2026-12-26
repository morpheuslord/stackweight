"""Variable precedence: each boundary of Ansible's order, lowest to highest."""

from pathlib import Path

import pytest

from stackweight.models.values import Origin
from stackweight.parsers.ansible.models import (
    AnsibleProject,
    Inventory,
    InventoryGroup,
    NearbyVars,
    Play,
    Role,
    RoleRef,
    Task,
)
from stackweight.parsers.ansible.roles import RoleUse
from stackweight.parsers.ansible.variables import host_groups, resolve_host, task_variables

ORIGIN = Origin(file="site.yml", line=1)


def project() -> AnsibleProject:
    inventory = Inventory(
        hosts={"web1": {"v": "inventory host", "h": 1}, "db1": {}},
        groups={
            "all": InventoryGroup(children=["prod", "web", "db"], vars={"v": "inventory all"}),
            "ungrouped": InventoryGroup(),
            "prod": InventoryGroup(children=["web"], vars={"v": "inventory prod"}),
            "web": InventoryGroup(hosts=["web1"], vars={"v": "inventory web"}),
            "db": InventoryGroup(hosts=["db1"]),
            "empty": InventoryGroup(),
        },
    )
    return AnsibleProject(
        inventory=inventory,
        roles={"app": Role(name="app", path="roles/app", defaults={"v": "role defaults"})},
        group_vars={
            "all": {"v": "group_vars all"},
            "prod": {"v": "group_vars prod"},
            "web": {"v": "group_vars web"},
        },
        host_vars={"web1": {"v": "host_vars"}},
    )


def play(**vars_: object) -> Play:
    return Play(hosts="web", vars=dict(vars_), origin=ORIGIN)


def task(role: str | None = "app", **kw: object) -> Task:
    return Task(module="ansible.builtin.debug", role=role, origin=ORIGIN, **kw)  # type: ignore[arg-type]


def value(p: AnsibleProject, pl: Play, t: Task, host: str = "web1", **kw: object) -> object:
    role = p.roles[t.role] if t.role else None
    ref = RoleRef(name="app", params=kw.pop("role_params", {}), vars=kw.pop("role_vars", {}))
    use = RoleUse(role, ref) if role is not None else None
    extra = kw.pop("extra", {})
    return task_variables(p, pl, t, host, extra, use=use, **kw)["v"]  # type: ignore[arg-type]


def strip(p: AnsibleProject, *, host_vars: bool = False, inv_host: bool = False) -> None:
    if host_vars:
        p.host_vars = {}
    if inv_host:
        p.inventory.hosts["web1"].pop("v")


def test_role_defaults_lose_to_inventory_all() -> None:
    p = project()
    p.group_vars = {}
    p.host_vars = {}
    p.inventory.hosts["web1"] = {}
    for name in ("prod", "web"):
        p.inventory.groups[name].vars = {}
    assert value(p, play(), task()) == "inventory all"
    p.inventory.groups["all"].vars = {}
    assert value(p, play(), task()) == "role defaults"


def test_inventory_all_loses_to_group_vars_all() -> None:
    p = project()
    p.group_vars = {"all": {"v": "group_vars all"}}
    p.host_vars = {}
    p.inventory.hosts["web1"] = {}
    for name in ("prod", "web"):
        p.inventory.groups[name].vars = {}
    assert value(p, play(), task()) == "group_vars all"


def test_role_defaults_lose_to_group_vars_all() -> None:
    p = project()
    p.group_vars = {"all": {"v": "group_vars all"}}
    p.inventory.groups["all"].vars = {}
    p.host_vars = {}
    p.inventory.hosts["web1"] = {}
    for name in ("prod", "web"):
        p.inventory.groups[name].vars = {}
    assert value(p, play(), task()) == "group_vars all"


def test_group_vars_all_lose_to_parent_group_and_parent_to_child() -> None:
    p = project()
    p.host_vars = {}
    p.inventory.hosts["web1"] = {}
    assert value(p, play(), task()) == "group_vars web"
    del p.group_vars["web"]
    assert value(p, play(), task()) == "group_vars prod"
    del p.group_vars["prod"]
    # Every file of group_vars wins over what the inventory itself says of a group.
    assert value(p, play(), task()) == "group_vars all"
    del p.group_vars["all"]
    assert value(p, play(), task()) == "inventory web"
    p.inventory.groups["web"].vars = {}
    assert value(p, play(), task()) == "inventory prod"


def test_files_next_to_the_inventory_lose_to_files_next_to_the_playbook() -> None:
    p = project()
    p.inventory_vars = NearbyVars(
        group_vars={"all": {"v": "beside all"}, "web": {"v": "beside web"}},
        host_vars={"web1": {"v": "beside host"}},
    )
    started = NearbyVars(group_vars={"all": {"v": "nearby all"}, "prod": {"v": "nearby prod"}})
    here = Play(hosts="web", nearby=started, origin=ORIGIN)
    assert value(p, here, task()) == "host_vars"
    p.host_vars = {}
    assert value(p, here, task()) == "beside host"
    p.inventory_vars.host_vars = {}
    p.inventory.hosts["web1"] = {}
    assert value(p, here, task()) == "nearby prod"
    assert value(p, play(), task()) == "group_vars web"
    p.group_vars = {"all": {"v": "group_vars all"}}
    assert value(p, play(), task()) == "beside web"
    p.inventory_vars.group_vars.pop("web")
    assert value(p, here, task()) == "nearby prod"
    started.group_vars.pop("prod")
    assert value(p, here, task()) == "nearby all"
    assert value(p, play(), task()) == "group_vars all"
    p.group_vars = {}
    assert value(p, play(), task()) == "beside all"


def test_groups_follow_their_longest_way_down_and_their_priority() -> None:
    p = project()
    groups = p.inventory.groups
    groups["all"].children.append("eu")
    groups["eu"] = InventoryGroup(children=["prod"])
    groups["db"].hosts.append("web1")
    # db is right below all, web below prod below eu.
    assert host_groups(p.inventory, "web1") == ["all", "db", "eu", "prod", "web"]
    groups["db"].vars["ansible_group_priority"] = "10"
    assert host_groups(p.inventory, "web1") == ["all", "eu", "db", "prod", "web"]
    groups["db"].vars["ansible_group_priority"] = "high"
    assert host_groups(p.inventory, "web1") == ["all", "db", "eu", "prod", "web"]


def test_group_vars_lose_to_host_vars() -> None:
    p = project()
    assert value(p, play(), task()) == "host_vars"
    strip(p, host_vars=True)
    assert value(p, play(), task()) == "inventory host"


def test_host_vars_lose_to_play_vars() -> None:
    assert value(project(), play(v="play vars"), task()) == "play vars"


def test_play_vars_lose_to_vars_files() -> None:
    files = [{"v": "first file"}, {"v": "second file"}]
    assert value(project(), play(v="play vars"), task(), vars_files=files) == "second file"


def test_vars_files_lose_to_role_vars() -> None:
    p = project()
    p.roles["app"].vars = {"v": "role vars"}
    assert value(p, play(), task(), vars_files=[{"v": "file"}]) == "role vars"
    assert value(p, play(), task(role=None), vars_files=[{"v": "file"}]) == "file"


def test_role_vars_lose_to_block_vars() -> None:
    p = project()
    p.roles["app"].vars = {"v": "role vars"}
    assert value(p, play(), task(block_vars={"v": "block"})) == "block"


def test_block_vars_lose_to_task_vars() -> None:
    t = task(block_vars={"v": "block"}, vars={"v": "task"})
    assert value(project(), play(), t) == "task"


def test_task_vars_lose_to_facts_and_parameters() -> None:
    t = task(vars={"v": "task"})
    assert value(project(), play(), t, read={"v": "include_vars"}) == "include_vars"
    seen: dict[str, object] = {"read": {"v": "include_vars"}, "facts": {"v": "fact"}}
    assert value(project(), play(), t, **seen) == "fact"
    assert value(project(), play(), t, **seen, role_params={"v": "param"}) == "param"
    t.include_params = {"v": "include"}
    assert value(project(), play(), t, **seen, role_params={"v": "param"}) == "include"


def test_the_vars_keyword_of_a_role_wins_over_role_vars_and_loses_to_task_vars() -> None:
    p = project()
    p.roles["app"].vars = {"v": "role vars"}
    assert value(p, play(), task(), role_vars={"v": "keyword"}) == "keyword"
    assert value(p, play(), task(vars={"v": "task"}), role_vars={"v": "keyword"}) == "task"


def test_extra_vars_win() -> None:
    t = task(vars={"v": "task"})
    got = value(project(), play(), t, role_params={"v": "param"}, extra={"v": "extra"})
    assert got == "extra"


def test_magic_variables() -> None:
    variables = task_variables(project(), play(), task(), "web1.example.com", {})
    assert variables["inventory_hostname_short"] == "web1"
    variables = task_variables(project(), play(), task(), "web1", {})
    assert variables["group_names"] == ["prod", "web"]
    assert variables["groups"]["prod"] == ["web1"]
    assert variables["h"] == 1


@pytest.mark.parametrize(
    ("pattern", "host"),
    [
        ("localhost", "localhost"),
        ("127.0.0.1", "localhost"),
        ("all", "web1"),
        ("*", "web1"),
        ("prod", "web1"),
        ("db", "db1"),
        ("db1", "db1"),
        ("web1,db1", "web1"),
        ("!web:db", "db1"),
        ("d*", "db1"),
        ("pro?", "web1"),
        ("nomatch*", "nomatch*"),
        ("empty", "empty"),
        ("cloud_hosts", "cloud_hosts"),
    ],
)
def test_resolve_host(pattern: str, host: str) -> None:
    assert resolve_host(project(), pattern) == host


def test_resolve_host_with_empty_inventory() -> None:
    assert resolve_host(AnsibleProject(), "all") == "all"
    assert resolve_host(AnsibleProject(), "localhost") == "localhost"


def test_host_groups_for_group_without_hosts() -> None:
    p = project()
    p.inventory.groups["prod"].children.append("empty")
    assert host_groups(p.inventory, "empty") == ["all", "prod", "empty"]
    assert host_groups(p.inventory, "localhost") == ["all"]


def test_group_cycles_do_not_hang(tmp_path: Path) -> None:
    p = project()
    p.inventory.groups["web"].children.append("prod")
    assert resolve_host(p, "prod") == "web1"
    assert "prod" in host_groups(p.inventory, "web1")
