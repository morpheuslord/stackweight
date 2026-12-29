from pathlib import Path

from server_support.markdown import read_markdown_table

from stackweight_server.rbac.permissions import OrgRole, Permission, ProjectRole
from stackweight_server.rbac.policy import (
    AGENT_KEY_PERMISSIONS,
    ORG_ROLE_PERMISSIONS,
    PROJECT_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    SUPERADMIN_PERMISSIONS,
)

SPEC_PATH = Path(__file__).parents[1] / "fixtures" / "permissions.md"
DOCS_PATH = Path(__file__).parents[4] / "docs" / "rbac.md"


def test_permission_matrix_matches_spec() -> None:
    rows = read_markdown_table(SPEC_PATH, heading="3.4 Permissions")
    assert len(rows) == 21
    for row in rows:
        perm = Permission(row["Permission"].strip("`"))
        for role in ("owner", "admin", "member"):
            if row[role] == "setting":
                continue  # covered by test_member_project_create_setting
            expected = row[role] == "yes"
            assert (perm in ORG_ROLE_PERMISSIONS[OrgRole(role)]) is expected, (perm, role)
        for role in ("maintainer", "editor", "viewer"):
            expected = row[role] == "yes"
            assert (perm in PROJECT_ROLE_PERMISSIONS[ProjectRole(role)]) is expected, (perm, role)
    listed = {Permission(r["Permission"].strip("`")) for r in rows}
    for_keys = AGENT_KEY_PERMISSIONS | {Permission.SECURITY_SCAN}
    assert listed | SUPERADMIN_PERMISSIONS | for_keys == set(Permission)


def test_access_control_doc_lists_the_same_table() -> None:
    documented = read_markdown_table(DOCS_PATH, heading="Permissions")
    assert documented == read_markdown_table(SPEC_PATH, heading="3.4 Permissions")


def test_special_permission_sets() -> None:
    assert {Permission.SCAN_SUBMIT} == AGENT_KEY_PERMISSIONS
    assert {p.value for p in SUPERADMIN_PERMISSIONS} == {
        "instance.pricing.refresh",
        "instance.settings.update",
        "instance.orgs.create",
        "instance.users.manage",
    }
    for perms in PROJECT_ROLE_PERMISSIONS.values():
        assert perms <= PROJECT_PERMISSIONS
