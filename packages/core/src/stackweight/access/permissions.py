"""Work out what each compute resource may do: IAM roles, role assignments and bindings."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Final

from stackweight.access.model import RolePermission
from stackweight.access.policies import Statement, covered, role_statements
from stackweight.access.reader import GraphReader, strings
from stackweight.models.resource import Resource

__all__ = ["COMPUTE_TYPES", "permissions"]

COMPUTE_TYPES: Final = (
    *("aws_instance", "aws_autoscaling_group", "aws_lambda_function", "aws_ecs_service"),
    *("aws_eks_node_group", "aws_apprunner_service", "aws_batch_job_definition"),
    *("azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine"),
    *("azurerm_linux_function_app", "azurerm_windows_function_app", "azurerm_linux_web_app"),
    *("azurerm_container_app", "azurerm_kubernetes_cluster"),
    *("google_compute_instance", "google_cloud_run_v2_service", "google_cloudfunctions2_function"),
    *("google_container_node_pool", "cloudflare_workers_script", "cloudflare_pages_project"),
)
"""Resources that run code and can hold a role."""

_GOOGLE_MEMBERS: Final = ("_iam_member", "_iam_binding")
_BINDING_TYPES: Final = (
    *("cloudflare_r2_bucket", "cloudflare_workers_kv_namespace", "cloudflare_d1_database"),
    *("cloudflare_queue", "cloudflare_hyperdrive_config", "cloudflare_workers_script"),
)


def permissions(reader: GraphReader) -> list[RolePermission]:
    """Return what every compute resource of the stack may do."""
    out: list[RolePermission] = []
    cache: dict[str, list[tuple[Statement, list[str]]]] = {}
    google = [r for r in reader.graph.resources.values() if r.type.endswith(_GOOGLE_MEMBERS)]
    assignments = list(reader.of_type("azurerm_role_assignment"))
    for holder in reader.of_type(*COMPUTE_TYPES):
        if holder.mode != "managed":
            continue
        if holder.provider == "aws":
            for role in _aws_roles(reader, holder):
                if role not in cache:
                    statements = role_statements(reader, reader.graph.resources[role])
                    cache[role] = [(s, covered(reader, s)) for s in statements]
                out.extend(_from_statement(holder, role, s, found) for s, found in cache[role])
        elif holder.provider == "azure":
            out.extend(_azure(reader, holder, assignments))
        elif holder.provider == "gcp":
            out.extend(_google(reader, holder, google))
        elif holder.provider == "cloudflare":
            targets = reader.references(holder, None, *_BINDING_TYPES)
            out.extend(
                RolePermission(holder=holder.address, role="binding", actions=["*"], targets=[t])
                for t in targets
            )
    return out


def _from_statement(
    holder: Resource, role: str, statement: Statement, targets: list[str]
) -> RolePermission:
    other = ", ".join(statement.resources) if not targets and statement.resources else None
    return RolePermission(
        holder=holder.address,
        role=role,
        effect=statement.effect,
        actions=list(statement.actions),
        targets=targets,
        resource="*" if "*" in statement.resources else other,
        known=statement.known and not statement.negated,
        policy=statement.policy,
    )


def _aws_roles(reader: GraphReader, holder: Resource) -> list[str]:
    """Return the IAM roles a compute resource runs with."""
    if holder.type == "aws_ecs_service":
        tasks = reader.references(holder, "task_definition", "aws_ecs_task_definition")
        return [r for t in tasks for r in reader.references(t, "task_role_arn", "aws_iam_role")]
    places: list[Resource] = [holder]
    templates = reader.references(holder, None, "aws_launch_template", "aws_launch_configuration")
    places.extend(reader.graph.resources[t] for t in templates)
    out: list[str] = []
    for place in places:
        out.extend(reader.references(place, None, "aws_iam_role"))
        named = reader.targets(place, "iam_instance_profile", "aws_iam_instance_profile")
        for profile in named:
            out.extend(reader.targets(reader.graph.resources[profile], "role", "aws_iam_role"))
    return list(dict.fromkeys(out))


def _azure(
    reader: GraphReader, holder: Resource, assignments: list[Resource]
) -> Iterator[RolePermission]:
    identities = {
        holder.address,
        *reader.references(holder, None, "azurerm_user_assigned_identity"),
    }
    for assignment in assignments:
        if not identities & set(reader.references(assignment, "principal_id")):
            continue
        scopes = reader.references(assignment, "scope")
        role = reader.known(assignment, "role_definition_name")
        yield RolePermission(
            holder=holder.address,
            role=assignment.address,
            actions=strings(role),
            targets=scopes,
            resource=None if scopes else str(reader.tree(assignment, "scope") or "scope not known"),
            known=role is not None,
            policy=assignment.address,
        )


def _google(
    reader: GraphReader, holder: Resource, members: list[Resource]
) -> Iterator[RolePermission]:
    accounts = set(reader.references(holder, None, "google_service_account"))
    names = {str(reader.known(reader.graph.resources[a], "account_id") or "") for a in accounts} - {
        ""
    }
    for member in members:
        given = [*strings(reader.tree(member, "member")), *strings(reader.tree(member, "members"))]
        named = {a for text in given for a in reader.in_text(text)}
        named.update(reader.references(member, "member"), reader.references(member, "members"))
        matched = named & accounts
        if not matched and not any(f":{n}@" in text for n in names for text in given):
            continue
        targets = [
            a
            for a in reader.references(member, None)
            if reader.graph.resources[a].type != "google_service_account"
        ]
        project = member.type.startswith("google_project")
        yield RolePermission(
            holder=holder.address,
            role=min(matched or accounts),
            actions=strings(reader.known(member, "role")),
            targets=[] if project else targets,
            resource="*" if project else None,
            known=reader.known(member, "role") is not None,
            policy=member.address,
        )
