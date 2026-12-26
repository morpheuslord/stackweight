"""What SAM's short resources become, against what SAM itself documents they expand to."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from support.templates import by_address, codes, parse, types, value

HEAD = "Transform: AWS::Serverless-2016-10-31\n"


def policies(stack_role: Any) -> str:
    """Return everything a role is allowed, as text."""
    return json.dumps({k: v.value for k, v in stack_role.attributes.items()})


def test_a_function_brings_its_role_and_takes_the_globals(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Globals:
          Function:
            Runtime: python3.13
            MemorySize: 512
            Timeout: 20
            Architectures: [arm64]
            Environment: {Variables: {STAGE: prod}}
        Resources:
          Resize:
            Type: AWS::Serverless::Function
            Properties:
              Handler: app.handler
              CodeUri: src/
              MemorySize: 2048
              Environment: {Variables: {TABLE: !Ref Images}}
              Policies:
                - DynamoDBCrudPolicy: {TableName: !Ref Images}
                - AWSXrayWriteOnlyAccess
          Images: {Type: AWS::Serverless::SimpleTable}
    """
    stack = parse(tmp_path, text)
    assert codes(stack) == []
    assert types(stack) == ["aws_dynamodb_table", "aws_iam_role", "aws_lambda_function"]
    found = by_address(stack)
    function, role = found["aws_lambda_function.Resize"], found["aws_iam_role.ResizeRole"]
    assert (value(function, "memory_size"), value(function, "timeout")) == (2048, 20)
    assert value(function, "architectures") == ["arm64"]
    (environment,) = function.attributes["environment"].value  # type: ignore[misc]
    assert environment["variables"]["STAGE"] == "prod"
    assert "dynamodb:GetItem" in policies(role)
    assert "aws_dynamodb_table.Images" in policies(role)
    links = {(e.source.partition(".")[2], e.target.partition(".")[2]) for e in stack.edges}
    assert ("aws_lambda_function.Resize", "aws_iam_role.ResizeRole") in links
    assert ("aws_lambda_function.Resize", "aws_dynamodb_table.Images") in links
    assert value(found["aws_dynamodb_table.Images"], "billing_mode") == "PAY_PER_REQUEST"


def test_events_become_their_own_resources(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Resources:
          Worker:
            Type: AWS::Serverless::Function
            Properties:
              Handler: app.handler
              Runtime: nodejs22.x
              InlineCode: "exports.handler = async () => {}"
              Events:
                Jobs: {Type: SQS, Properties: {Queue: !GetAtt Queue.Arn, BatchSize: 5}}
                Changes:
                  Type: DynamoDB
                  Properties: {Stream: !GetAtt Table.StreamArn, StartingPosition: LATEST}
                Nightly: {Type: Schedule, Properties: {Schedule: rate(1 day)}}
                Later: {Type: ScheduleV2, Properties: {ScheduleExpression: rate(1 hour)}}
                Upload: {Type: S3, Properties: {Bucket: !Ref Bucket, Events: "s3:ObjectCreated:*"}}
                Notice: {Type: SNS, Properties: {Topic: !Ref Topic}}
                Placed: {Type: EventBridgeRule, Properties: {Pattern: {source: [shop]}}}
                Lines:
                  Type: CloudWatchLogs
                  Properties: {LogGroupName: !Ref Logs, FilterPattern: ERROR}
          Queue: {Type: AWS::SQS::Queue}
          Bucket: {Type: AWS::S3::Bucket}
          Topic: {Type: AWS::SNS::Topic}
          Logs: {Type: AWS::Logs::LogGroup}
          Table:
            Type: AWS::DynamoDB::Table
            Properties:
              KeySchema: [{AttributeName: id, KeyType: HASH}]
              AttributeDefinitions: [{AttributeName: id, AttributeType: S}]
              BillingMode: PAY_PER_REQUEST
              StreamSpecification: {StreamViewType: NEW_IMAGE}
    """
    stack = parse(tmp_path, text)
    assert codes(stack) == []
    found = types(stack)
    assert found.count("aws_lambda_event_source_mapping") == 2
    assert found.count("aws_cloudwatch_event_rule") == 2
    assert found.count("aws_scheduler_schedule") == 1
    assert found.count("aws_sns_topic_subscription") == 1
    assert found.count("aws_cloudwatch_log_subscription_filter") == 1
    reached = {
        e.source.partition(".")[2]
        for e in stack.edges
        if e.target == "cloudformation.aws_lambda_function.Worker"
    }
    assert {"aws_lambda_event_source_mapping.WorkerJobs", "aws_s3_bucket.Bucket"} <= reached


def test_api_events_make_one_shared_api(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Resources:
          List:
            Type: AWS::Serverless::Function
            Properties:
              Handler: a.b
              Runtime: python3.13
              CodeUri: s3://code/list.zip
              Events:
                Get: {Type: Api, Properties: {Path: /items, Method: get}}
                Put: {Type: Api, Properties: {Path: /items, Method: put}}
                Fast: {Type: HttpApi, Properties: {Path: /fast, Method: get}}
    """
    stack = parse(tmp_path, text)
    found = by_address(stack)
    assert "aws_api_gateway_rest_api.ServerlessRestApi" in found
    assert "aws_apigatewayv2_api.ServerlessHttpApi" in found
    assert types(stack).count("aws_api_gateway_stage") == 1


def test_a_function_left_out_adds_no_route(tmp_path: Path) -> None:
    function = "{Type: AWS::Serverless::Function, %sProperties: {Events: {E: {Type: %s, %s}}}}"
    kinds = {"Api": "aws_api_gateway_rest_api", "HttpApi": "aws_apigatewayv2_api"}
    for kind, type_ in kinds.items():
        kept = function % ("", kind, "Properties: {Path: /kept, Method: get}")
        gone = function % ("Condition: Never, ", kind, "Properties: {Path: /gone, Method: get}")
        text = f"{HEAD}Conditions: {{Never: !Equals [a, b]}}\nResources:\n"
        stack = parse(tmp_path / kind, f"{text}  Kept: {kept}\n  Gone: {gone}\n")
        assert stack.unknowns == []
        (api,) = (r for r in stack.resources if r.type == type_)
        assert "/kept" in str(api.attributes["body"].value)
        assert "Gone" not in str(api.attributes["body"])


def test_provisioned_concurrency_and_other_types(tmp_path: Path) -> None:
    files = {
        "template.yaml": """
            Transform: AWS::Serverless-2016-10-31
            Resources:
              Checkout:
                Type: AWS::Serverless::Function
                Properties:
                  Handler: a.b
                  Runtime: java21
                  CodeUri: .
                  AutoPublishAlias: live
                  ProvisionedConcurrencyConfig: {ProvisionedConcurrentExecutions: 25}
                  Layers: [!Ref Shared]
                  FunctionUrlConfig: {AuthType: NONE}
              Shared: {Type: AWS::Serverless::LayerVersion, Properties: {ContentUri: layer/}}
              Flow:
                Type: AWS::Serverless::StateMachine
                Properties:
                  Type: EXPRESS
                  Definition: {StartAt: Pay, States: {Pay: {Type: Pass, End: true}}}
                  Policies: [LambdaInvokePolicy: {FunctionName: !Ref Checkout}]
              Part: {Type: AWS::Serverless::Application, Properties: {Location: ./part.yaml}}
              Shared2:
                Type: AWS::Serverless::Application
                Properties: {Location: {ApplicationId: "arn:aws:x", SemanticVersion: 1.0.0}}
        """,
        "part.yaml": "Resources: {Queue: {Type: AWS::SQS::Queue}}\n",
    }
    stack = parse(tmp_path, files)
    found = by_address(stack)
    assert "Part.aws_sqs_queue.Queue" in found
    assert value(found["aws_sfn_state_machine.Flow"], "type") == "EXPRESS"
    provisioned = [r for r in stack.resources if "provisioned_concurren" in str(r.attributes)]
    assert provisioned, types(stack)
    assert "aws_lambda_function_url" in types(stack)
    assert codes(stack) == ["nested_template_missing"]


def test_unknown_policy_templates_and_events_do_not_stop_the_rest(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Resources:
          Odd:
            Type: AWS::Serverless::Function
            Properties:
              Handler: a.b
              Runtime: python3.13
              Policies: [{NoSuchPolicy: {}}, 7]
              Events: {Bad: {Type: Telepathy}, Worse: nothing, Api: {Type: Api, Properties: 3}}
          Broken: {Type: AWS::Serverless::Function, Properties: [1]}
          Nothing: {Type: AWS::Serverless::Api}
    """
    stack = parse(tmp_path, text)
    assert "aws_lambda_function.Odd" in by_address(stack)


def test_queues_and_topics_sam_makes_for_failures(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Resources:
          Work:
            Type: AWS::Serverless::Function
            Properties:
              Handler: a.b
              Runtime: python3.13
              InlineCode: "def b(event, context): pass"
              EventInvokeConfig:
                MaximumRetryAttempts: 1
                DestinationConfig: {OnFailure: {Type: SQS}, OnSuccess: {Type: SNS}}
              Events:
                Daily:
                  Type: Schedule
                  Properties: {Schedule: rate(1 day), DeadLetterConfig: {Type: SQS}}
    """
    found = by_address(parse(tmp_path, text))
    assert "aws_sqs_queue.WorkEventInvokeConfigOnFailureQueue" in found
    assert "aws_sns_topic.WorkEventInvokeConfigOnSuccessTopic" in found
    assert "aws_sqs_queue.WorkDailyQueue" in found


def test_apis_on_one_domain_share_its_record(tmp_path: Path) -> None:
    text = """
        Transform: AWS::Serverless-2016-10-31
        Globals:
          WebSocketApi: &domain
            Domain:
              DomainName: api.example.com
              CertificateArn: arn:aws:acm:ap-south-1:1:certificate/x
              Route53: {HostedZoneId: Z1}
          HttpApi: *domain
        Resources:
          Live: {Type: AWS::Serverless::WebSocketApi, Properties: {StageName: live}}
          Calls: {Type: AWS::Serverless::HttpApi}
          Data:
            Type: AWS::Serverless::GraphQLApi
            Properties:
              SchemaInline: "type Query { a: String }"
              Auth: {Type: AWS_IAM}
              DataSources:
                DynamoDb: {Rows: {TableName: !Ref Rows}}
          Rows: {Type: AWS::Serverless::SimpleTable}
    """
    stack = parse(tmp_path, text)
    assert types(stack).count("aws_route53_record") == 1
    assert types(stack).count("aws_apigatewayv2_domain_name") == 1
    links = {(e.source.partition(".")[2], e.target.partition(".")[2]) for e in stack.edges}
    assert ("aws_appsync_datasource.DataRowsDynamoDBDataSource", "aws_dynamodb_table.Rows") in links
