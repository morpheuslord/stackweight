"""The permissions SAM grants: policy templates and connectors, as plain IAM statements."""

from __future__ import annotations

import functools
import importlib.resources
from collections.abc import Mapping, Sequence
from typing import Any, Final

from stackweight.yamlsafe import load_yaml

__all__ = ["connector_statements", "policy_document", "template_statements"]

type Raw = dict[str, Any]

_CONNECTED: Final[Mapping[tuple[str, str], tuple[str, ...]]] = {
    ("AWS::Lambda::Function", "Write"): ("lambda:InvokeAsync", "lambda:InvokeFunction"),
    ("AWS::S3::Bucket", "Read"): ("s3:GetObject*", "s3:ListBucket*", "s3:ListMultipartUploadParts"),
    ("AWS::S3::Bucket", "Write"): (
        *("s3:AbortMultipartUpload", "s3:DeleteObject*", "s3:PutObject*", "s3:RestoreObject"),
    ),
    ("AWS::DynamoDB::Table", "Read"): (
        *("dynamodb:GetItem", "dynamodb:Query", "dynamodb:Scan", "dynamodb:BatchGetItem"),
        *("dynamodb:ConditionCheckItem", "dynamodb:PartiQLSelect"),
    ),
    ("AWS::DynamoDB::Table", "Write"): (
        *("dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"),
        *("dynamodb:BatchWriteItem", "dynamodb:PartiQLDelete", "dynamodb:PartiQLInsert"),
        "dynamodb:PartiQLUpdate",
    ),
    ("AWS::SQS::Queue", "Read"): ("sqs:ReceiveMessage", "sqs:GetQueueAttributes"),
    ("AWS::SQS::Queue", "Write"): (
        *("sqs:DeleteMessage", "sqs:SendMessage", "sqs:ChangeMessageVisibility"),
        "sqs:PurgeQueue",
    ),
    ("AWS::SNS::Topic", "Write"): ("sns:Publish",),
    ("AWS::StepFunctions::StateMachine", "Read"): ("states:Describe*", "states:ListExecutions"),
    ("AWS::StepFunctions::StateMachine", "Write"): ("states:Start*", "states:StopExecution"),
    ("AWS::Events::EventBus", "Write"): ("events:PutEvents",),
}
"""What a connector lets a function or state machine do with each kind of destination, from
https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/reference-sam-connector.html."""

_INSIDE: Final = {"AWS::S3::Bucket": "/*", "AWS::DynamoDB::Table": "/index/*"}


@functools.cache
def _templates() -> Mapping[str, Sequence[Mapping[str, list[str]]]]:
    file = importlib.resources.files(__package__) / "sam_policies.yaml"
    found: Mapping[str, Sequence[Mapping[str, list[str]]]] = load_yaml(file.read_text("utf-8"))
    return found


def template_statements(name: str, parameters: object) -> list[Raw] | None:
    """Return the statements of a SAM policy template, or ``None`` when there is none.

    Args:
        name: The template (``S3ReadPolicy``).
        parameters: The values given to it, functions included; they are filled in with
            ``Fn::Sub``.
    """
    template = _templates().get(name)
    if template is None:
        return None
    given = {str(k): v for k, v in parameters.items()} if isinstance(parameters, Mapping) else {}
    return [
        {
            "Effect": "Allow",
            "Action": list(statement["actions"]),
            "Resource": [_filled(r, given) for r in statement["resources"]],
        }
        for statement in template
    ]


def _filled(resource: str, given: Mapping[str, Any]) -> object:
    used = {k: v for k, v in given.items() if f"${{{k}}}" in resource}
    if "${" not in resource:
        return resource
    return {"Fn::Sub": [resource, used]}


def connector_statements(destination: str, arn: object, permissions: object) -> list[Raw]:
    """Return what a connector allows on a resource of type ``destination``."""
    wanted = permissions if isinstance(permissions, list) else [permissions]
    actions = [a for p in wanted for a in _CONNECTED.get((destination, str(p)), ())]
    if not actions:
        return []
    resources = [arn]
    if destination in _INSIDE:
        resources.append({"Fn::Join": ["", [arn, _INSIDE[destination]]]})
    return [{"Effect": "Allow", "Action": actions, "Resource": resources}]


def policy_document(statements: Sequence[Any]) -> Raw:
    """Return a policy document holding ``statements``."""
    return {"Version": "2012-10-17", "Statement": list(statements)}
