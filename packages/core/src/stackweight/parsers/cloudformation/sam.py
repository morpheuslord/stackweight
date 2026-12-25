"""Expand AWS SAM resources into the CloudFormation resources they stand for.

``AWS::Serverless-2016-10-31`` is a macro that AWS runs while deploying. This module does the
same on the raw template, functions untouched, with the logical ids SAM gives, so a
``!Ref ServerlessRestApi`` elsewhere in the template still finds its resource. Only what
says something about cost, load, links or access is made: authorizers, request models and
gateway responses are left out. The generated resources are listed at
https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-specification-generated-resources.html.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.parsers.cloudformation.sam_events import Events
from stackweight.parsers.cloudformation.sam_policies import (
    connector_statements,
    policy_document,
    template_statements,
)

__all__ = ["SAM_TRANSFORM", "expand_sam"]

type Raw = dict[str, Any]

SAM_TRANSFORM: Final = "AWS::Serverless-2016-10-31"
_SAM: Final = "AWS::Serverless::"
_KEPT: Final = ("Condition", "DependsOn", "DeletionPolicy", "UpdateReplacePolicy", "Metadata")
_BASIC: Final = "service-role/AWSLambdaBasicExecutionRole"
_IN_VPC: Final = "service-role/AWSLambdaVPCAccessExecutionRole"
_TRACED: Final = "AWSXrayWriteOnlyAccess"
_ALPHANUMERIC: Final = re.compile(r"[^A-Za-z0-9]")
_LAMBDA_SAME: Final = (
    *("Architectures", "CapacityProviderConfig", "CodeSigningConfigArn", "Description"),
    *("DurableConfig", "Environment", "EphemeralStorage", "FileSystemConfigs", "FunctionName"),
    *("FunctionScalingConfig", "Handler", "ImageConfig", "KmsKeyArn", "Layers", "LoggingConfig"),
    *("MemorySize", "PackageType", "ReservedConcurrentExecutions", "Runtime", "SnapStart"),
    *("Timeout", "VpcConfig"),
)
"""Properties a serverless function shares with ``AWS::Lambda::Function``."""


def expand_sam(resources: Mapping[str, Any], shared: Mapping[str, Any]) -> tuple[Raw, Raw]:
    """Return the resources with every SAM one replaced by what it stands for.

    Args:
        resources: The raw ``Resources`` section.
        shared: The raw ``Globals`` section.

    Returns:
        The new resources, and conditions to add to the template's own (for an implicit API
        whose routes all belong to conditional functions).
    """
    return _Expansion(resources, shared).run()


def merged(shared: Any, own: Any) -> Any:  # noqa: ANN401
    """Combine a value from ``Globals`` with a resource's own, as SAM does.

    Maps are merged, lists joined with the shared items first, and anything else is replaced.
    """
    if isinstance(shared, Mapping) and isinstance(own, Mapping):
        if _is_function(shared) or _is_function(own):
            return own
        return {
            **shared,
            **{k: merged(shared[k], v) if k in shared else v for k, v in own.items()},
        }
    if isinstance(shared, list) and isinstance(own, list):
        return [*shared, *own]
    return own


def _is_function(value: Mapping[str, Any]) -> bool:
    return len(value) == 1 and next(iter(value)).startswith(("Ref", "Fn::"))


def _pick(source: Mapping[str, Any], *names: str, **renamed: str) -> Raw:
    """Copy the named properties that are set; ``renamed`` gives new name to old name."""
    out = {n: source[n] for n in names if n in source}
    out.update({new: source[old] for new, old in renamed.items() if old in source})
    return out


def _tags(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, Mapping) and not _is_function(value):
        return [{"Key": k, "Value": v} for k, v in value.items()]
    return value


def _listed(value: Any) -> list[Any]:  # noqa: ANN401
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


class _Expansion:
    """Expands one template."""

    def __init__(self, resources: Mapping[str, Any], shared: Mapping[str, Any]) -> None:
        self.source = resources
        self.shared = shared
        self.out: Raw = {}
        self.events = Events(self.out, shared)
        self.makers: dict[str, Callable[[str, Raw], Raw | None]] = {
            "Function": self._function,
            "Api": self._api,
            "HttpApi": self._http_api,
            "WebSocketApi": self._web_socket_api,
            "SimpleTable": self._table,
            "LayerVersion": self._layer,
            "StateMachine": self._state_machine,
            "Application": self._application,
            "GraphQLApi": self._graphql_api,
            "CapacityProvider": self._capacity_provider,
        }

    def run(self) -> tuple[Raw, Raw]:
        connectors: list[tuple[Raw, Mapping[str, Any]]] = []
        for name, body in self.source.items():
            if not isinstance(body, Mapping):
                continue
            embedded = body.get("Connectors")
            if isinstance(embedded, Mapping):
                for item in embedded.values():
                    if isinstance(item, Mapping) and isinstance(item.get("Properties"), Mapping):
                        source = {"Id": name, **dict(item.get("SourceReference") or {})}
                        connectors.append((source, item["Properties"]))
            kind = str(body.get("Type", ""))
            if kind == f"{_SAM}Connector":
                properties = body.get("Properties")
                if isinstance(properties, Mapping) and isinstance(
                    properties.get("Source"), Mapping
                ):
                    connectors.append((dict(properties["Source"]), properties))
                continue
            if not kind.startswith(_SAM):
                self.out[name] = body
                continue
            self._expand(name, kind.removeprefix(_SAM), body)
        self.events.finish()
        for source, properties in connectors:
            self._connect(source, properties)
        return self.out, self.events.conditions

    def _expand(self, name: str, kind: str, body: Mapping[str, Any]) -> None:
        own = body.get("Properties")
        shared = self.shared.get(kind)
        properties = merged(shared if isinstance(shared, Mapping) else {}, own or {})
        maker = self.makers.get(kind)
        if maker is None:
            # A kind this version does not know stays, and is reported as not mapped.
            self.out[name] = {**body, "Properties": properties}
            return
        before = set(self.out)
        self.events.condition = body.get("Condition")
        made = maker(name, dict(properties) if isinstance(properties, Mapping) else {})
        if made is not None:
            self.out[name] = made
        kept = _pick(body, *_KEPT)
        for new in self.out.keys() - before:
            extra = kept if new == name else _pick(body, "Condition")
            self.out[new] = {**self.out[new], **extra}

    # Functions and state machines

    def _function(self, name: str, given: Raw) -> Raw:
        made = _pick(given, *_LAMBDA_SAME, Code="CodeUri")
        if "InlineCode" in given:
            made["Code"] = {"ZipFile": given["InlineCode"]}
        if "ImageUri" in given:
            made["Code"] = {"ImageUri": given["ImageUri"]}
            made.setdefault("PackageType", "Image")
        if "Tracing" in given:
            made["TracingConfig"] = {"Mode": given["Tracing"]}
        if isinstance(given.get("DeadLetterQueue"), Mapping):
            made["DeadLetterConfig"] = _pick(given["DeadLetterQueue"], "TargetArn")
        if "Tags" in given:
            made["Tags"] = _tags(given["Tags"])
        policies = [_BASIC, *([_IN_VPC] if "VpcConfig" in given else [])]
        if given.get("Tracing") in ("Active", "PassThrough"):
            policies.append(_TRACED)
        made["Role"] = given.get("Role") or self._role(name, given, "lambda", policies)
        target: Any = {"Fn::GetAtt": [name, "Arn"]}
        alias = given.get("AutoPublishAlias")
        if alias:
            target = self._alias(name, alias, given)
        address = given.get("FunctionUrlConfig")
        if isinstance(address, Mapping):
            self.out[f"{name}Url"] = {
                "Type": "AWS::Lambda::Url",
                "Properties": {
                    **_pick(address, "AuthType", "InvokeMode"),
                    "TargetFunctionArn": target,
                },
            }
        self.events.of_function(name, target, given.get("Events"))
        self.events.outcomes(name, given.get("EventInvokeConfig"))
        return {"Type": "AWS::Lambda::Function", "Properties": made}

    def _alias(self, name: str, alias: Any, given: Raw) -> Any:  # noqa: ANN401
        version, label = f"{name}Version", _ALPHANUMERIC.sub("", str(alias))
        label = f"{name}Alias{label if isinstance(alias, str) else ''}"
        self.out[version] = {
            "Type": "AWS::Lambda::Version",
            "Properties": {"FunctionName": {"Ref": name}},
        }
        self.out[label] = {
            "Type": "AWS::Lambda::Alias",
            "Properties": {
                "Name": alias,
                "FunctionName": {"Ref": name},
                "FunctionVersion": {"Fn::GetAtt": [version, "Version"]},
                **_pick(given, "ProvisionedConcurrencyConfig"),
            },
        }
        return {"Ref": label}

    def _role(self, name: str, given: Raw, service: str, managed: list[str]) -> Raw:
        """Make the role SAM creates when none is given, and return a reference to it."""
        arns: list[Any] = [_managed_arn(p) for p in managed]
        inline: list[Any] = []
        for index, policy in enumerate(_listed(given.get("Policies"))):
            if isinstance(policy, str):
                arns.append(policy if ":" in policy else _managed_arn(policy))
            elif isinstance(policy, Mapping):
                statements = _statements(policy)
                if statements is None:
                    arns.append(policy)  # a reference to a managed policy
                    continue
                inline.append(
                    {
                        "PolicyName": f"{name}RolePolicy{index}",
                        "PolicyDocument": policy_document(statements),
                    }
                )
        trusted = given.get("AssumeRolePolicyDocument") or policy_document(
            [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": [f"{service}.amazonaws.com"]},
                    "Action": ["sts:AssumeRole"],
                }
            ]
        )
        self.out[f"{name}Role"] = {
            "Type": "AWS::IAM::Role",
            "Properties": {
                "AssumeRolePolicyDocument": trusted,
                "ManagedPolicyArns": arns,
                "Policies": inline,
            },
        }
        return {"Fn::GetAtt": [f"{name}Role", "Arn"]}

    def _state_machine(self, name: str, given: Raw) -> Raw:
        made = _pick(
            given,
            *("Definition", "DefinitionSubstitutions"),
            StateMachineName="Name",
            StateMachineType="Type",
            LoggingConfiguration="Logging",
            TracingConfiguration="Tracing",
        )
        uri = given.get("DefinitionUri")
        if uri is not None:
            made["DefinitionS3Location"] = uri
        if "Tags" in given:
            made["Tags"] = _tags(given["Tags"])
        role = given.get("Role")
        if role is None and "Policies" in given:
            role = self._role(name, given, "states", [])
        if role is not None:
            made["RoleArn"] = role
        self.events.of_state_machine(name, given.get("Events"))
        return {"Type": "AWS::StepFunctions::StateMachine", "Properties": made}

    # APIs

    def _api(self, name: str, given: Raw) -> None:
        self.events.rest_api(name, given)

    def _http_api(self, name: str, given: Raw) -> None:
        self.events.http_api(name, given)

    def _web_socket_api(self, name: str, given: Raw) -> Raw:
        stage = given.get("StageName", "default")
        self.out[f"{name}Stage"] = {
            "Type": "AWS::ApiGatewayV2::Stage",
            "Properties": {
                "ApiId": {"Ref": name},
                "StageName": stage,
                **_pick(given, "AccessLogSettings", "DefaultRouteSettings"),
            },
        }
        routes = given.get("Routes")
        for route, spec in routes.items() if isinstance(routes, Mapping) else ():
            if not isinstance(spec, Mapping):
                continue
            label = f"{name}{_ALPHANUMERIC.sub('', str(route)).capitalize()}"
            function = spec.get("FunctionArn")
            self.out[f"{label}Integration"] = {
                "Type": "AWS::ApiGatewayV2::Integration",
                "Properties": {
                    "ApiId": {"Ref": name},
                    "IntegrationType": "AWS_PROXY",
                    "IntegrationUri": {
                        "Fn::Sub": ["${Function}/invocations", {"Function": function}]
                    },
                },
            }
            self.out[f"{label}Route"] = {
                "Type": "AWS::ApiGatewayV2::Route",
                "Properties": {
                    "ApiId": {"Ref": name},
                    "RouteKey": route,
                    "Target": {"Fn::Sub": f"integrations/${{{label}Integration}}"},
                },
            }
        self.out.update(self.events.domain(name, given.get("Domain"), http=True))
        made = {"ProtocolType": "WEBSOCKET", **_pick(given, "Name", "Description", "Tags")}
        return {"Type": "AWS::ApiGatewayV2::Api", "Properties": made}

    def _graphql_api(self, name: str, given: Raw) -> Raw:
        made = _pick(given, "Name", "Visibility", "XrayEnabled")
        made["AuthenticationType"] = "API_KEY"
        auth = given.get("Auth")
        if isinstance(auth, Mapping) and "Type" in auth:
            made["AuthenticationType"] = auth["Type"]
        if "Tags" in given:
            made["Tags"] = _tags(given["Tags"])
        cache = given.get("Cache")
        if isinstance(cache, Mapping):
            self.out[f"{name}ApiCache"] = {
                "Type": "AWS::AppSync::ApiCache",
                "Properties": {"ApiId": {"Fn::GetAtt": [name, "ApiId"]}, **cache},
            }
        self._data_sources(name, given.get("DataSources"))
        return {"Type": "AWS::AppSync::GraphQLApi", "Properties": made}

    def _data_sources(self, name: str, sources: Any) -> None:  # noqa: ANN401
        """Expand the tables and functions a GraphQL API reads from."""
        for kind, items in sources.items() if isinstance(sources, Mapping) else ():
            for label, given in items.items() if isinstance(items, Mapping) else ():
                if not isinstance(given, Mapping):
                    continue
                made: Raw = {"ApiId": {"Fn::GetAtt": [name, "ApiId"]}, "Name": label}
                store = "DynamoDB" if kind == "DynamoDb" else kind
                if kind == "DynamoDb":
                    made["Type"] = "AMAZON_DYNAMODB"
                    made["DynamoDBConfig"] = _pick(given, "TableName")
                elif kind == "Lambda":
                    made["Type"] = "AWS_LAMBDA"
                    made["LambdaConfig"] = {"LambdaFunctionArn": given.get("FunctionArn")}
                else:
                    continue
                self.out[f"{name}{label}{store}DataSource"] = {
                    "Type": "AWS::AppSync::DataSource",
                    "Properties": made,
                }

    # Everything else

    def _table(self, _name: str, given: Raw) -> Raw:
        key = given.get("PrimaryKey")
        key = key if isinstance(key, Mapping) else {}
        attribute = key.get("Name", "id")
        kind = str(key.get("Type", "String"))[:1].upper()
        made = _pick(given, "TableName", "PointInTimeRecoverySpecification", "SSESpecification")
        made["AttributeDefinitions"] = [{"AttributeName": attribute, "AttributeType": kind}]
        made["KeySchema"] = [{"AttributeName": attribute, "KeyType": "HASH"}]
        if "ProvisionedThroughput" in given:
            made["ProvisionedThroughput"] = given["ProvisionedThroughput"]
        else:
            made["BillingMode"] = "PAY_PER_REQUEST"
        if "Tags" in given:
            made["Tags"] = _tags(given["Tags"])
        return {"Type": "AWS::DynamoDB::Table", "Properties": made}

    def _layer(self, name: str, given: Raw) -> Raw:
        made = _pick(given, "LayerName", "CompatibleRuntimes", "Description", Content="ContentUri")
        made.setdefault("LayerName", name)
        return {"Type": "AWS::Lambda::LayerVersion", "Properties": made}

    def _application(self, _name: str, given: Raw) -> Raw:
        location = given.get("Location")
        if isinstance(location, Mapping) and "ApplicationId" in location:
            application = location["ApplicationId"]
            location = {"Fn::Join": ["", ["serverless application ", application]]}
        made = _pick(given, "Parameters")
        return {
            "Type": "AWS::CloudFormation::Stack",
            "Properties": {"TemplateURL": location, **made},
        }

    def _capacity_provider(self, _name: str, given: Raw) -> Raw:
        made = _pick(given, "CapacityProviderName", "InstanceRequirements", "KmsKeyArn")
        made["CapacityProviderScalingConfig"] = given.get("ScalingConfig", {})
        made["VpcConfig"] = given.get("VpcConfig", {})
        if "Tags" in given:
            made["Tags"] = _tags(given["Tags"])
        return {"Type": "AWS::Lambda::CapacityProvider", "Properties": made}

    def _connect(self, source: Raw, properties: Mapping[str, Any]) -> None:
        """Give a connector's source, or a destination that polls it, the policy it needs."""
        for destination in _listed(properties.get("Destination")):
            if not isinstance(destination, Mapping):
                continue
            holder: Mapping[str, Any] = source
            target: Mapping[str, Any] = destination
            if self._type(source) in ("AWS::DynamoDB::Table", "AWS::SQS::Queue"):
                holder, target = destination, source
            role = self._role_of(holder)
            kind = self._type(target)
            name = target.get("Id")
            arn = target.get("Arn") or {"Fn::GetAtt": [name, "Arn"]}
            if kind in ("AWS::SNS::Topic", "AWS::StepFunctions::StateMachine") and name:
                arn = {"Ref": name}
            statements = connector_statements(kind, arn, properties.get("Permissions"))
            if role is None or not statements:
                continue
            label = f"{source.get('Id', '')}To{name or 'Destination'}Policy"
            self.out[label] = {
                "Type": "AWS::IAM::ManagedPolicy",
                "Properties": {"PolicyDocument": policy_document(statements), "Roles": [role]},
            }

    def _type(self, end: Mapping[str, Any]) -> str:
        body = self.out.get(end["Id"]) if isinstance(end.get("Id"), str) else None
        found = body.get("Type") if isinstance(body, Mapping) else end.get("Type")
        return str(found or "").replace(f"{_SAM}Function", "AWS::Lambda::Function")

    def _role_of(self, end: Mapping[str, Any]) -> Any:  # noqa: ANN401
        if "RoleName" in end:
            return end["RoleName"]
        body = self.out.get(end["Id"]) if isinstance(end.get("Id"), str) else None
        properties = body.get("Properties") if isinstance(body, Mapping) else None
        if not isinstance(properties, Mapping):
            return None
        role = properties.get("Role", properties.get("RoleArn"))
        named = role.get("Fn::GetAtt") if isinstance(role, Mapping) else None
        if isinstance(named, str):
            named = named.split(".", 1)
        return {"Ref": named[0]} if isinstance(named, list) and named else None


def _managed_arn(name: str) -> Any:  # noqa: ANN401
    return {"Fn::Sub": f"arn:${{AWS::Partition}}:iam::aws:policy/{name}"}


def _statements(policy: Mapping[str, Any]) -> list[Any] | None:
    """Return an inline policy's statements, or ``None`` for a reference to a policy."""
    if "Statement" in policy:
        return _listed(policy["Statement"])
    document = policy.get("PolicyDocument")
    if isinstance(document, Mapping):
        return _listed(document.get("Statement"))
    if len(policy) == 1:
        [(name, parameters)] = policy.items()
        return template_statements(name, parameters)
    return None
