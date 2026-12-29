"""Permissions and roles. Code checks permissions, never role names."""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    """Every permission the server checks."""

    ORG_DELETE = "org.delete"
    ORG_OWNERS_MANAGE = "org.owners.manage"
    ORG_SETTINGS_UPDATE = "org.settings.update"
    ORG_MEMBERS_MANAGE = "org.members.manage"
    ORG_TEAMS_MANAGE = "org.teams.manage"
    ORG_AUDIT_READ = "org.audit.read"
    ORG_READ = "org.read"
    PROJECT_CREATE = "project.create"
    PROJECT_DELETE = "project.delete"
    PROJECT_SETTINGS_UPDATE = "project.settings.update"
    PROJECT_ACCESS_MANAGE = "project.access.manage"
    PROJECT_READ = "project.read"
    AGENTKEY_MANAGE = "agentkey.manage"
    SCAN_CREATE = "scan.create"
    SCAN_DELETE = "scan.delete"
    SCAN_READ = "scan.read"
    SCAN_UPDATE = "scan.update"
    SCENARIO_WRITE = "scenario.write"
    DEFINITIONS_WRITE = "definitions.write"
    BENCHMARKS_IMPORT = "benchmarks.import"
    HISTORY_WRITE = "history.write"
    SCAN_SUBMIT = "scan.submit"
    SECURITY_SCAN = "security.scan"
    INSTANCE_PRICING_REFRESH = "instance.pricing.refresh"
    INSTANCE_SETTINGS_UPDATE = "instance.settings.update"
    INSTANCE_ORGS_CREATE = "instance.orgs.create"
    INSTANCE_USERS_MANAGE = "instance.users.manage"


class OrgRole(StrEnum):
    """Organisation roles, one per member."""

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class ProjectRole(StrEnum):
    """Project roles, granted to a user or a team."""

    MAINTAINER = "maintainer"
    EDITOR = "editor"
    VIEWER = "viewer"


class SubjectType(StrEnum):
    """Who a project grant is for."""

    USER = "user"
    TEAM = "team"


class AgentKeyScope(StrEnum):
    """What an agent key may do on its own project, chosen when the key is made."""

    SCAN_SUBMIT = "scan.submit"
    """Send scans read on the agent's machine."""
    RESULTS_READ = "results.read"
    """Read the project's scans and evaluation results, as a viewer can; nothing is changed."""
    SCANS_MANAGE = "scans.manage"
    """Rename and delete the project's scans."""
    HISTORY_WRITE = "history.write"
    """Start, merge and close branches, tag scans and bring earlier ones back."""
    PROJECT_SETTINGS = "project.settings"
    """Change a project's name, settings, deployments and live mark. Only a personal key can have
    it, when its person allowed that at the sign-in; their role is checked on every call."""
    SECURITY_SCAN = "security.scan"
    """Take the project's cloud scans and answer them, for the security scanner. It reads nothing
    else of the project and changes nothing else."""
