"""The one table that maps roles to permissions (design section 3.4)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from stackweight_server.rbac.permissions import OrgRole, Permission, ProjectRole

P = Permission

#: Permissions that apply to one project.
PROJECT_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        P.PROJECT_DELETE,
        P.PROJECT_SETTINGS_UPDATE,
        P.PROJECT_ACCESS_MANAGE,
        P.PROJECT_READ,
        P.AGENTKEY_MANAGE,
        P.SCAN_CREATE,
        P.SCAN_DELETE,
        P.SCAN_READ,
        P.SCENARIO_WRITE,
        P.DEFINITIONS_WRITE,
        P.BENCHMARKS_IMPORT,
    }
)

_VIEWER = frozenset({P.PROJECT_READ, P.SCAN_READ})
_EDITOR = _VIEWER | {P.SCAN_CREATE, P.SCENARIO_WRITE, P.DEFINITIONS_WRITE, P.BENCHMARKS_IMPORT}
_MAINTAINER = PROJECT_PERMISSIONS

PROJECT_ROLE_PERMISSIONS: Mapping[ProjectRole, frozenset[Permission]] = MappingProxyType(
    {
        ProjectRole.MAINTAINER: _MAINTAINER,
        ProjectRole.EDITOR: _EDITOR,
        ProjectRole.VIEWER: _VIEWER,
    }
)

_ADMIN = (
    frozenset(
        {
            P.ORG_SETTINGS_UPDATE,
            P.ORG_MEMBERS_MANAGE,
            P.ORG_TEAMS_MANAGE,
            P.ORG_AUDIT_READ,
            P.ORG_READ,
            P.PROJECT_CREATE,
        }
    )
    | _MAINTAINER
)

#: Organisation-wide permissions, including the project permissions owners and admins hold
#: on every project. ``project.create`` for members depends on the organisation setting
#: ``members_can_create_projects`` and is added by the authoriser.
ORG_ROLE_PERMISSIONS: Mapping[OrgRole, frozenset[Permission]] = MappingProxyType(
    {
        OrgRole.OWNER: _ADMIN | {P.ORG_DELETE, P.ORG_OWNERS_MANAGE},
        OrgRole.ADMIN: _ADMIN,
        OrgRole.MEMBER: frozenset({P.ORG_READ}),
    }
)

#: Instance administration, held only by superadmins.
SUPERADMIN_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        P.INSTANCE_PRICING_REFRESH,
        P.INSTANCE_SETTINGS_UPDATE,
        P.INSTANCE_ORGS_CREATE,
        P.INSTANCE_USERS_MANAGE,
    }
)

#: What an agent key may do, on its own project only.
AGENT_KEY_PERMISSIONS: frozenset[Permission] = frozenset({P.SCAN_SUBMIT})
