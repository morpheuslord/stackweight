"""Policies in templates name resources by ARN, with the account and region left open."""

from __future__ import annotations

from pathlib import Path

from support.platform_prices import catalog
from support.templates import parse

from stackweight.access import AccessMap, access_map
from stackweight.graph.build import build_graph

TEXT = """
    Parameters: {Actions: {Type: CommaDelimitedList}}
    Resources:
      Work:
        Type: AWS::Lambda::Function
        Properties:
          Role: !GetAtt Role.Arn
          Handler: a.b
          Runtime: python3.13
          Code: {S3Bucket: b, S3Key: k}
      Table:
        Type: AWS::DynamoDB::Table
        Properties:
          TableName: orders
          BillingMode: PAY_PER_REQUEST
          KeySchema: [{AttributeName: id, KeyType: HASH}]
          AttributeDefinitions: [{AttributeName: id, AttributeType: S}]
      Media: {Type: AWS::S3::Bucket}
      Role:
        Type: AWS::IAM::Role
        Properties:
          AssumeRolePolicyDocument:
            Statement:
              - Effect: Allow
                Principal: {Service: lambda.amazonaws.com}
                Action: sts:AssumeRole
          Policies:
            - PolicyName: work
              PolicyDocument:
                Statement:
                  - Effect: Allow
                    Action: [dynamodb:PutItem]
                    Resource: !Sub arn:aws:dynamodb:${AWS::Region}:${AWS::AccountId}:table/orders
                  - Effect: Allow
                    Action: s3:GetObject
                    Resource: !Sub ${Media.Arn}/*
                  - {Effect: Allow, Action: !Ref Actions, Resource: "*"}
"""


def _map(tmp_path: Path) -> AccessMap:
    return access_map(build_graph(parse(tmp_path, TEXT), catalog()))[0]


def test_what_a_function_may_do(tmp_path: Path) -> None:
    held = {p.actions[0]: p for p in _map(tmp_path).permissions if p.known}
    assert held["dynamodb:PutItem"].targets == ["cloudformation.aws_dynamodb_table.Table"]
    assert held["s3:GetObject"].targets == ["cloudformation.aws_s3_bucket.Media"]


def test_actions_from_a_parameter_without_a_value_are_not_known(tmp_path: Path) -> None:
    unread = [p for p in _map(tmp_path).permissions if not p.known]
    assert len(unread) == 1
