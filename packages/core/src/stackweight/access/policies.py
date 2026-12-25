"""Read AWS IAM policies into plain statements, from JSON text or policy document blocks.

A policy AWS manages is not in the code. The ones whose name says what they allow
(``AmazonS3ReadOnlyAccess``) and the usual runtime ones are known; any other is marked as not
read, never as allowing nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from stackweight.access.reader import GraphReader, blocks, parse_document, strings
from stackweight.models.resource import Resource

__all__ = ["SERVICE_TYPES", "Statement", "covered", "role_statements"]

SERVICE_TYPES: Final[Mapping[str, tuple[str, ...]]] = {
    "athena": ("aws_athena_workgroup",),
    "bedrock": ("aws_bedrock_provisioned_model_throughput",),
    "dynamodb": ("aws_dynamodb_table",),
    "ecr": ("aws_ecr_repository",),
    "elasticache": ("aws_elasticache_cluster", "aws_elasticache_replication_group"),
    "es": ("aws_opensearch_domain", "aws_elasticsearch_domain"),
    "events": ("aws_cloudwatch_event_bus",),
    "firehose": ("aws_kinesis_firehose_delivery_stream",),
    "glue": ("aws_glue_catalog_database", "aws_glue_catalog_table", "aws_glue_job"),
    "kinesis": ("aws_kinesis_stream",),
    "kms": ("aws_kms_key",),
    "lambda": ("aws_lambda_function",),
    "logs": ("aws_cloudwatch_log_group",),
    "rds-db": ("aws_db_instance", "aws_rds_cluster"),
    "redshift-data": ("aws_redshift_cluster", "aws_redshiftserverless_workgroup"),
    "s3": ("aws_s3_bucket",),
    "secretsmanager": ("aws_secretsmanager_secret",),
    "sns": ("aws_sns_topic",),
    "sqs": ("aws_sqs_queue",),
    "ssm": ("aws_ssm_parameter",),
    "states": ("aws_sfn_state_machine",),
}
"""Resource types each service's actions act on."""

_MANAGED: Final = re.compile(
    r"policy/(?:service-role/)?(?:Amazon|AWS)?(\w+?)(FullAccess|ReadOnlyAccess)$"
)
_MANAGED_SERVICES: Final = {
    "s3": "s3",
    "dynamodb": "dynamodb",
    "sqs": "sqs",
    "sns": "sns",
    "kinesis": "kinesis",
    "kinesisfirehose": "firehose",
    "athena": "athena",
    "lambda_": "lambda",
    "elasticache": "elasticache",
    "eventbridge": "events",
    "stepfunctions": "states",
    "redshift": "redshift-data",
    "opensearchservice": "es",
    "bedrock": "bedrock",
    "cloudwatchlogs": "logs",
    "ssm": "ssm",
}
_RUNTIME_POLICIES: Final[Mapping[str, tuple[str, ...]]] = {
    "AWSLambdaBasicExecutionRole": ("logs:*",),
    "AWSLambdaVPCAccessExecutionRole": ("logs:*", "ec2:*NetworkInterface*"),
    "AWSXRayDaemonWriteAccess": ("xray:Put*",),
    "AmazonECSTaskExecutionRolePolicy": ("ecr:Get*", "logs:CreateLogStream", "logs:PutLogEvents"),
    "AmazonSSMManagedInstanceCore": ("ssm:*", "ssmmessages:*", "ec2messages:*"),
    "CloudWatchAgentServerPolicy": ("cloudwatch:PutMetricData", "logs:*"),
}
"""Managed policies that let a function, task or instance run, by what they allow."""
_READ_ACTIONS: Final = ("Get*", "List*", "Describe*", "Query", "Scan", "Batch*")


@dataclass(frozen=True, slots=True)
class Statement:
    """One policy statement in plain form.

    Attributes:
        effect: ``allow`` or ``deny``.
        actions: The actions; empty when the policy could not be read.
        resources: The resources as text, references kept as ``${address.attribute}``.
        policy: Address or ARN of the policy.
        known: Whether the policy was read.
        negated: The statement uses ``NotAction`` or ``NotResource``.
        implied: Resources the unread policy refers to.
    """

    effect: Literal["allow", "deny"]
    actions: tuple[str, ...]
    resources: tuple[str, ...]
    policy: str
    known: bool = True
    negated: bool = False
    implied: tuple[str, ...] = ()


def role_statements(reader: GraphReader, role: Resource) -> list[Statement]:
    """Return every statement attached to an IAM role, from each way of attaching one."""
    out: list[Statement] = []
    for block in blocks(reader.tree(role, "inline_policy")):
        out.extend(_from_text(reader, role, "inline_policy", block.get("policy")))
    for inline in reader.of_type("aws_iam_role_policy"):
        if role.address in reader.targets(inline, "role", "aws_iam_role"):
            out.extend(_from_text(reader, inline, "policy", reader.tree(inline, "policy")))
    for text in strings(reader.tree(role, "managed_policy_arns")):
        out.extend(_attached(reader, role, "managed_policy_arns", text))
    for link in reader.of_type("aws_iam_role_policy_attachment", "aws_iam_policy_attachment"):
        named = reader.targets(link, "role", "aws_iam_role")
        named += reader.targets(link, "roles", "aws_iam_role")
        if role.address in named:
            for text in strings(reader.tree(link, "policy_arn")) or [""]:
                out.extend(_attached(reader, link, "policy_arn", text))
    return out


def _attached(reader: GraphReader, holder: Resource, name: str, text: str) -> Iterator[Statement]:
    named = reader.in_text(text) or reader.references(holder, name, "aws_iam_policy")
    policies = [a for a in named if reader.graph.resources[a].type == "aws_iam_policy"]
    for address in policies:
        policy = reader.graph.resources[address]
        if policy.mode == "managed":
            yield from _from_text(reader, policy, "policy", reader.tree(policy, "policy"))
        else:
            text = str(reader.known(policy, "arn") or reader.known(policy, "name") or address)
            yield from _managed(text)
    if not policies:
        yield from _managed(text or holder.address)


def _managed(arn: str) -> Iterator[Statement]:
    """Yield what an AWS managed policy allows, for the ones whose name says it."""
    if arn.endswith("/AdministratorAccess"):
        yield Statement("allow", ("*",), ("*",), arn)
        return
    runtime = _RUNTIME_POLICIES.get(arn.rpartition("/")[2])
    if runtime is not None:
        yield Statement("allow", runtime, ("*",), arn)
        return
    match = _MANAGED.search(arn if "/" in arn else f"policy/{arn}")
    service = _MANAGED_SERVICES.get(match[1].lower()) if match else None
    if match is None or service is None:
        yield Statement("allow", (), (), arn, known=False)
        return
    suffixes = ("*",) if match[2] == "FullAccess" else _READ_ACTIONS
    yield Statement("allow", tuple(f"{service}:{a}" for a in suffixes), ("*",), arn)


def _from_text(
    reader: GraphReader, holder: Resource, name: str, value: object
) -> Iterator[Statement]:
    """Yield the statements of a policy given as JSON, or by a policy document data source."""
    document = parse_document(value)
    if document is not None:
        for block in blocks(document.get("Statement")):
            yield _statement(block, holder.address)
        return
    documents = reader.in_text(value) if isinstance(value, str) else []
    documents = documents or reader.references(holder, name, "aws_iam_policy_document")
    sources = [
        reader.graph.resources[a]
        for a in documents
        if reader.graph.resources[a].type == "aws_iam_policy_document"
    ]
    for source in sources:
        for block in blocks(reader.tree(source, "statement")):
            yield _document_statement(block, holder.address)
    if not sources:
        implied = tuple(reader.references(holder, name))
        yield Statement("allow", (), (), holder.address, known=False, implied=implied)


def _statement(block: Mapping[str, Any], policy: str) -> Statement:
    actions = strings(block.get("Action")) or strings(block.get("NotAction"))
    return Statement(
        effect="deny" if block.get("Effect") == "Deny" else "allow",
        actions=tuple(actions),
        resources=tuple(strings(block.get("Resource")) or strings(block.get("NotResource"))),
        policy=policy,
        known=all(
            strings(block[key])
            for key in ("Action", "NotAction", "Resource", "NotResource")
            if key in block
        )
        and not any("${" in action.partition(":")[0] for action in actions),
        negated="NotAction" in block or "NotResource" in block,
    )


def _document_statement(block: Mapping[str, Any], policy: str) -> Statement:
    actions = strings(block.get("actions"))
    resources = strings(block.get("resources"))
    return Statement(
        effect="deny" if str(block.get("effect")).lower() == "deny" else "allow",
        actions=tuple(actions or strings(block.get("not_actions"))),
        resources=tuple(resources or strings(block.get("not_resources"))),
        policy=policy,
        known=bool(actions or block.get("not_actions")),
        negated=bool(block.get("not_actions") or block.get("not_resources")),
    )


def covered(reader: GraphReader, statement: Statement) -> list[str]:
    """Return the stack's resources a statement covers, of the types its actions act on."""
    if not statement.known:
        kinds = {t for types in SERVICE_TYPES.values() for t in types}
        return [a for a in statement.implied if reader.graph.resources[a].type in kinds]
    services = {a.partition(":")[0].lower() for a in statement.actions}
    every = "*" in services
    types = [t for s, ts in SERVICE_TYPES.items() if every or s in services for t in ts]
    out: list[str] = []
    for text in statement.resources:
        if text == "*":
            out.extend(r.address for r in reader.of_type(*types))
            continue
        named = [a for a in reader.in_text(text) if reader.graph.resources[a].type in types]
        out.extend(named or _by_arn(reader, text, types))
    return list(dict.fromkeys(out))


def _by_arn(reader: GraphReader, text: str, types: list[str]) -> list[str]:
    """Match a literal ARN to a resource by the name at its end; ``*`` matches any text."""
    # The account and region may be left open; the name at the end has to be known.
    tail = text.split(":", 5)[-1]
    if "${" in tail or not text.startswith("arn:"):
        return []
    name = re.split(r"[/:]", tail)
    wanted = next((p for p in name if p and p not in _ARN_KINDS), "")
    pattern = re.compile(re.escape(wanted).replace(r"\*", ".*"))
    out = []
    for resource in reader.of_type(*types):
        known = (reader.known(resource, n) for n in ("bucket", "name", "function_name"))
        if any(isinstance(k, str) and pattern.fullmatch(k) for k in known):
            out.append(resource.address)
    return out


_ARN_KINDS: Final = frozenset(
    {"table", "function", "log-group", "secret", "key", "stream", "workgroup", "parameter"}
)
