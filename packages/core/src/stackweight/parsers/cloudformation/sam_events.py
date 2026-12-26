"""Expand the events of SAM functions and state machines, and the APIs their routes make.

An ``Api`` or ``HttpApi`` event adds a route to the API it names, or to the implicit one SAM
creates (``ServerlessRestApi``, ``ServerlessHttpApi``). The other events become the resource
that sends them: an event source mapping, a rule, a schedule, a subscription.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

__all__ = ["Events"]

type Raw = dict[str, Any]

_ALPHANUMERIC: Final = re.compile(r"[^A-Za-z0-9]")
_IMPLICIT_REST: Final = "ServerlessRestApi"
_IMPLICIT_HTTP: Final = "ServerlessHttpApi"
_SOURCES: Final = {
    "SQS": "Queue",
    "Kinesis": "Stream",
    "DynamoDB": "Stream",
    "MSK": "Stream",
    "MQ": "Broker",
    "DocumentDB": "Cluster",
    "SelfManagedKafka": None,
}
"""Events a function polls for, and the property that names the source."""
_NOT_SOURCE: Final = frozenset({"Queue", "Stream", "Broker", "Cluster", "SecretsManagerKmsKeyId"})
_STAGE_SETTINGS: Final = (
    *("AccessLogSetting", "CacheClusterEnabled", "CacheClusterSize", "MethodSettings"),
    *("TracingEnabled", "Variables"),
)
_METHODS: Final = {"any": "x-amazon-apigateway-any-method"}


@dataclass(slots=True)
class _Api:
    """An API being put together from its own properties and its routes."""

    given: Raw
    http: bool
    paths: dict[str, Raw] = field(default_factory=dict)
    conditions: list[Any] = field(default_factory=list)
    condition: Any = None
    implicit: bool = False


class Events:
    """Collects the events of one template and writes the resources they make to ``out``."""

    def __init__(self, out: Raw, shared: Mapping[str, Any]) -> None:
        """Write to ``out``; ``shared`` is the ``Globals`` section, for the implicit APIs."""
        self.out = out
        self.shared = shared
        self.condition: Any = None
        self.conditions: Raw = {}
        self._apis: dict[str, _Api] = {}
        self._waiting: list[tuple[str, bool, str, str, Any, Any]] = []
        self._notifications: dict[str, list[Raw]] = {}
        self._domains: dict[str, str] = {}

    # APIs

    def rest_api(self, name: str, given: Raw) -> None:
        """Declare an ``AWS::Serverless::Api``."""
        self._apis[name] = _Api(given, http=False, condition=self.condition)

    def http_api(self, name: str, given: Raw) -> None:
        """Declare an ``AWS::Serverless::HttpApi``."""
        self._apis[name] = _Api(given, http=True, condition=self.condition)

    def _route(self, given: Mapping[str, Any], target: Any, *, http: bool) -> None:  # noqa: ANN401
        """Keep a route until every API is declared; the template may list them later."""
        api = given.get("ApiId" if http else "RestApiId")
        name = api.get("Ref") if isinstance(api, Mapping) else api
        if api is None:
            name = _IMPLICIT_HTTP if http else _IMPLICIT_REST
        if not isinstance(name, str):
            return  # an API of another stack, such as an import
        path, method = str(given.get("Path", "$default")), str(given.get("Method", "any")).lower()
        self._waiting.append((name, http, path, method, target, self.condition))

    def finish(self) -> None:
        """Write every API with its routes, and the notifications of buckets."""
        for name, entries in self._notifications.items():
            if isinstance(self.out.get(name), Mapping):
                self.out[name] = _notified(self.out[name], entries)
        for name, http, path, method, target, condition in self._waiting:
            api = self._apis.get(name)
            if api is None:
                if name not in (_IMPLICIT_HTTP, _IMPLICIT_REST):
                    continue  # a plain AWS::ApiGateway::RestApi of the template
                section = self.shared.get("HttpApi" if http else "Api")
                given = dict(section) if isinstance(section, Mapping) else {}
                given.setdefault("StageName", "$default" if http else "Prod")
                api = self._apis[name] = _Api(given, http=http, implicit=True)
            api.conditions.append(condition)
            integration = {"uri": _invocation(target), "type": "aws_proxy", "httpMethod": "POST"}
            operation: Raw = {"x-amazon-apigateway-integration": integration}
            if isinstance(condition, str):  # a function that is left out has no route
                operation = {"Fn::If": [condition, operation, {"Ref": "AWS::NoValue"}]}
            api.paths.setdefault(path, {})[_METHODS.get(method, method)] = operation
        for name, api in self._apis.items():
            made = self._http(name, api) if api.http else self._rest(name, api)
            condition = api.condition
            if api.implicit and api.conditions and None not in api.conditions:
                condition = self._any_of(name, api.conditions)
            for key, body in made.items():
                self.out[key] = {**body, "Condition": condition} if condition else body

    def _any_of(self, name: str, conditions: list[Any]) -> str:
        """Return a condition that holds when any of the routes' functions is created."""
        distinct = list(dict.fromkeys(str(c) for c in conditions))
        if len(distinct) == 1:
            return distinct[0]
        made = f"{name}Condition"
        combined: Any = {"Condition": distinct[0]}
        for other in distinct[1:]:
            combined = {"Fn::Or": [combined, {"Condition": other}]}
        self.conditions[made] = combined
        return made

    def _rest(self, name: str, api: _Api) -> Raw:
        given = api.given
        body = given.get("DefinitionBody")
        made: Raw = {k: given[k] for k in ("Name", "Description") if k in given}
        made["Body"] = _with_paths(body, api.paths)
        if "EndpointConfiguration" in given:
            endpoint = given["EndpointConfiguration"]
            if isinstance(endpoint, str):
                endpoint = {"Types": [endpoint]}
            elif isinstance(endpoint, Mapping) and "Type" in endpoint:
                endpoint = {
                    "Types": [endpoint["Type"]],
                    "VpcEndpointIds": endpoint.get("VPCEndpointIds"),
                }
            made["EndpointConfiguration"] = endpoint
        if "Tags" in given:
            made["Tags"] = _tag_list(given["Tags"])
        stage = given.get("StageName", "Prod")
        settings = {k: given[k] for k in _STAGE_SETTINGS if k in given}
        label = f"{name}{_ALPHANUMERIC.sub('', stage) if isinstance(stage, str) else ''}Stage"
        out: Raw = {
            name: {"Type": "AWS::ApiGateway::RestApi", "Properties": made},
            f"{name}Deployment": {
                "Type": "AWS::ApiGateway::Deployment",
                "Properties": {"RestApiId": {"Ref": name}},
            },
            label: {
                "Type": "AWS::ApiGateway::Stage",
                "Properties": {
                    "RestApiId": {"Ref": name},
                    "DeploymentId": {"Ref": f"{name}Deployment"},
                    "StageName": stage,
                    **settings,
                },
            },
        }
        out.update(self.domain(name, given.get("Domain"), http=False))
        return out

    def _http(self, name: str, api: _Api) -> Raw:
        given = api.given
        made: Raw = {k: given[k] for k in ("Name", "Description") if k in given}
        made["ProtocolType"] = "HTTP"
        made["Body"] = _with_paths(given.get("DefinitionBody"), api.paths)
        if "Tags" in given:
            made["Tags"] = given["Tags"]
        stage = given.get("StageName", "$default")
        default = "ApiGatewayDefaultStage" if stage == "$default" else "Stage"
        shown = _ALPHANUMERIC.sub("", stage) if isinstance(stage, str) else ""
        label = f"{name}{'' if stage == '$default' else shown}{default}"
        settings = {
            k: given[k] for k in ("AccessLogSettings", "DefaultRouteSettings") if k in given
        }
        out: Raw = {
            name: {"Type": "AWS::ApiGatewayV2::Api", "Properties": made},
            label: {
                "Type": "AWS::ApiGatewayV2::Stage",
                "Properties": {
                    **{"ApiId": {"Ref": name}, "StageName": stage, "AutoDeploy": True},
                    **settings,
                },
            },
        }
        out.update(self.domain(name, given.get("Domain"), http=True))
        return out

    def domain(self, name: str, domain: Any, *, http: bool) -> Raw:  # noqa: ANN401
        """Return the custom domain of an API and its DNS record, once for each domain."""
        if not isinstance(domain, Mapping) or "DomainName" not in domain:
            return {}
        label = f"{name}DomainName"
        if self._domains.setdefault(str(domain["DomainName"]), label) != label:
            return {}  # another API answers on the same domain, under another path
        family = "ApiGatewayV2" if http else "ApiGateway"
        out: Raw = {
            label: {
                "Type": f"AWS::{family}::DomainName",
                "Properties": {"DomainName": domain["DomainName"]},
            }
        }
        route = domain.get("Route53")
        if isinstance(route, Mapping):
            target = "RegionalDomainName"
            if not http and domain.get("EndpointConfiguration", "EDGE") == "EDGE":
                target = "DistributionDomainName"
            zone = {k: route[k] for k in ("HostedZoneId", "HostedZoneName") if k in route}
            record = {
                "Name": domain["DomainName"],
                "Type": "A",
                "AliasTarget": {
                    "DNSName": {"Fn::GetAtt": [label, target]},
                    "HostedZoneId": route.get("DistributionDomainName", "Z2FDTNDATAQYW2"),
                },
            }
            out[f"{name}RecordSetGroup"] = {
                "Type": "AWS::Route53::RecordSetGroup",
                "Properties": {**zone, "RecordSets": [record]},
            }
        return out

    # Events

    def of_function(self, name: str, target: Any, events: Any) -> None:  # noqa: ANN401
        """Expand the events of a function; ``target`` is what they invoke."""
        for label, kind, given in _events(events):
            key = f"{name}{label}"
            if kind in ("Api", "HttpApi"):
                self._route(given, target, http=kind == "HttpApi")
            elif kind in _SOURCES:
                self._mapping(key, _SOURCES[kind], given, target)
            elif kind == "S3":
                self._bucket(given, target)
            elif kind == "SNS":
                self._subscription(key, given, target)
            elif kind == "CloudWatchLogs":
                self.out[key] = {
                    "Type": "AWS::Logs::SubscriptionFilter",
                    "Properties": {**given, "DestinationArn": target},
                }
            elif kind == "IoTRule":
                self.out[key] = {
                    "Type": "AWS::IoT::TopicRule",
                    "Properties": {
                        "TopicRulePayload": {
                            "Sql": given.get("Sql"),
                            "Actions": [{"Lambda": {"FunctionArn": target}}],
                        }
                    },
                }
            else:
                self._scheduled(key, kind, given, target)

    def of_state_machine(self, name: str, events: Any) -> None:  # noqa: ANN401
        """Expand the events of a state machine."""
        for label, kind, given in _events(events):
            if kind in ("Api", "HttpApi"):
                self._route(given, {"Ref": name}, http=kind == "HttpApi")
            else:
                self._scheduled(f"{name}{label}", kind, given, {"Ref": name})

    def outcomes(self, name: str, settings: Any) -> None:  # noqa: ANN401
        """Expand where a function's asynchronous results go; SAM makes what is not named."""
        if not isinstance(settings, Mapping):
            return
        ends = settings.get("DestinationConfig")
        made: Raw = {}
        for side in ("OnSuccess", "OnFailure"):
            end = ends.get(side) if isinstance(ends, Mapping) else None
            if not isinstance(end, Mapping):
                continue
            target, kind = end.get("Destination"), end.get("Type")
            if target is None and kind in ("SQS", "SNS"):
                label = f"{name}EventInvokeConfig{side}{'Queue' if kind == 'SQS' else 'Topic'}"
                type_ = "AWS::SQS::Queue" if kind == "SQS" else "AWS::SNS::Topic"
                self.out[label] = {"Type": type_, "Properties": {}}
                target = {"Fn::GetAtt": [label, "Arn"]} if kind == "SQS" else {"Ref": label}
            made[side] = {"Destination": target}
        same = ("MaximumEventAgeInSeconds", "MaximumRetryAttempts")
        self.out[f"{name}EventInvokeConfig"] = {
            "Type": "AWS::Lambda::EventInvokeConfig",
            "Properties": {
                "FunctionName": {"Ref": name},
                "Qualifier": "$LATEST",
                "DestinationConfig": made,
                **{k: settings[k] for k in same if k in settings},
            },
        }

    def _mapping(self, key: str, source: str | None, given: Raw, target: Any) -> None:  # noqa: ANN401
        made = {k: v for k, v in given.items() if k not in _NOT_SOURCE}
        if source is not None and source in given:
            made["EventSourceArn"] = given[source]
        made["FunctionName"] = target
        self.out[key] = {"Type": "AWS::Lambda::EventSourceMapping", "Properties": made}

    def _bucket(self, given: Raw, target: Any) -> None:  # noqa: ANN401
        """Add the function to the bucket's own notifications, as SAM does."""
        bucket = given.get("Bucket")
        name = bucket.get("Ref") if isinstance(bucket, Mapping) else None
        if isinstance(name, str):
            entry: Raw = {"Event": given.get("Events"), "Function": target}
            self._notifications.setdefault(name, []).append(entry)

    def _subscription(self, key: str, given: Raw, target: Any) -> None:  # noqa: ANN401
        queue = given.get("SqsSubscription")
        endpoint, protocol = target, "lambda"
        if queue:
            settings = queue if isinstance(queue, Mapping) else {}
            arn = settings.get("QueueArn")
            if arn is None:
                self.out[f"{key}Queue"] = {"Type": "AWS::SQS::Queue", "Properties": {}}
                arn = {"Fn::GetAtt": [f"{key}Queue", "Arn"]}
            self.out[f"{key}EventSourceMapping"] = {
                "Type": "AWS::Lambda::EventSourceMapping",
                "Properties": {
                    "EventSourceArn": arn,
                    "FunctionName": target,
                    "BatchSize": settings.get("BatchSize", 10),
                },
            }
            endpoint, protocol = arn, "sqs"
        self.out[key] = {
            "Type": "AWS::SNS::Subscription",
            "Properties": {
                "TopicArn": given.get("Topic"),
                "Endpoint": endpoint,
                "Protocol": protocol,
            },
        }

    def _scheduled(self, key: str, kind: str, given: Raw, target: Any) -> None:  # noqa: ANN401
        if kind == "ScheduleV2":
            self.out[key] = {
                "Type": "AWS::Scheduler::Schedule",
                "Properties": {
                    **{
                        k: v
                        for k, v in given.items()
                        if k in ("Name", "ScheduleExpression", "State")
                    },
                    "Target": {"Arn": target},
                },
            }
            return
        entry: Raw = {"Arn": target, "Id": f"{key}Target"}
        dead = given.get("DeadLetterConfig")
        if isinstance(dead, Mapping):
            label = dead.get("QueueLogicalId", f"{key}Queue")
            if "Arn" not in dead and isinstance(label, str):
                self.out[label] = {"Type": "AWS::SQS::Queue", "Properties": {}}
                dead = {"Arn": {"Fn::GetAtt": [label, "Arn"]}}
            entry["DeadLetterConfig"] = {"Arn": dead.get("Arn")}
        made: Raw = {"Targets": [entry]}
        if kind == "Schedule":
            made["ScheduleExpression"] = given.get("Schedule")
            made.update({k: given[k] for k in ("Name", "State") if k in given})
        elif kind in ("EventBridgeRule", "CloudWatchEvent"):
            made["EventPattern"] = given.get("Pattern")
            made.update({k: given[k] for k in ("EventBusName", "State") if k in given})
        else:
            return  # AlexaSkill and Cognito only add a permission or a trigger
        self.out[key] = {"Type": "AWS::Events::Rule", "Properties": made}


def _events(events: Any) -> list[tuple[str, str, Raw]]:  # noqa: ANN401
    if not isinstance(events, Mapping):
        return []
    out = []
    for label, event in events.items():
        if isinstance(event, Mapping):
            given = event.get("Properties")
            out.append(
                (label, str(event.get("Type")), dict(given) if isinstance(given, Mapping) else {})
            )
    return out


def _notified(body: Mapping[str, Any], entries: list[Raw]) -> Raw:
    properties = body.get("Properties")
    properties = dict(properties) if isinstance(properties, Mapping) else {}
    found = properties.get("NotificationConfiguration")
    settings = dict(found) if isinstance(found, Mapping) else {}
    settings["LambdaConfigurations"] = [*settings.get("LambdaConfigurations", []), *entries]
    properties["NotificationConfiguration"] = settings
    return {**body, "Properties": properties}


def _with_paths(body: Any, paths: Mapping[str, Raw]) -> Any:  # noqa: ANN401
    """Return an API definition with the routes that events add."""
    if not isinstance(body, Mapping):
        return {"openapi": "3.0.1", "paths": dict(paths)}
    own = body.get("paths")
    combined = dict(own) if isinstance(own, Mapping) else {}
    for path, methods in paths.items():
        there = combined.get(path)
        combined[path] = {**methods, **there} if isinstance(there, Mapping) else methods
    return {**body, "paths": combined}


def _invocation(target: Any) -> Any:  # noqa: ANN401
    text = (
        "arn:${AWS::Partition}:apigateway:${AWS::Region}:lambda:path/2015-03-31/functions/"
        "${Target}/invocations"
    )
    return {"Fn::Sub": [text, {"Target": target}]}


def _tag_list(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, Mapping) and not any(k.startswith(("Ref", "Fn::")) for k in value):
        return [{"Key": k, "Value": v} for k, v in value.items()]
    return value
