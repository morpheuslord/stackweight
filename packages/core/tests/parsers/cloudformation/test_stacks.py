"""Parameters, conditions, nested stacks, exports and stack sets of whole templates."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from support.templates import attribute, by_address, codes, parse, value

from stackweight.models.graph import EdgeKind
from stackweight.models.values import Source
from stackweight.parsers.cloudformation.stacks import MAX_STACKS

SERVER = """
    Parameters:
      Size: {Type: String, Default: t3.micro}
      Image: {Type: String}
    Resources:
      Web:
        Type: AWS::EC2::Instance
        Properties: {InstanceType: !Ref Size, ImageId: !Ref Image}
"""


def test_where_a_parameter_comes_from(tmp_path: Path) -> None:
    stack = parse(tmp_path, SERVER)
    web = by_address(stack)["aws_instance.Web"]
    size, image = attribute(web, "instance_type"), attribute(web, "ami")
    assert (size.value, size.source) == ("t3.micro", Source.DEFAULT)
    assert image.is_unknown
    record = next(u for u in stack.unknowns if u.attribute == "ami")
    assert (record.variable, record.fillable) == ("Image", True)
    assert image.origin is not None
    assert (image.origin.file, image.origin.line) == ("template.yaml", 6)


def test_var_sets_a_parameter(tmp_path: Path) -> None:
    given = {"AWS::Region": "eu-west-1", "Size": "m6i.large", "Image": "ami-1", "Nope": "x"}
    stack = parse(tmp_path, SERVER, variables=given)
    web = by_address(stack)["aws_instance.Web"]
    assert (value(web, "instance_type"), web.placement.region.value) == ("m6i.large", "eu-west-1")
    assert attribute(web, "instance_type").source is Source.VARIABLE
    assert [w.message for w in stack.warnings] == [
        "nothing in the code takes a value for Nope, so the one given is not used"
    ]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("template.parameters.json", '[{"ParameterKey": "Size", "ParameterValue": "m1"}]'),
        ("template-params.yaml", "Size: m1\n"),
        ("parameters.json", '{"Parameters": {"Size": "m1"}, "Tags": {"a": "b"}}'),
        ("params/template.json", '["Size=m1"]'),
        ("samconfig.toml", '[default.deploy.parameters]\nparameter_overrides = "Size=\\"m1\\""\n'),
        ("samconfig.toml", '[default.global.parameters]\nparameter_overrides = ["Size=m1"]\n'),
    ],
)
def test_parameter_files_beside_the_template(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(text, encoding="utf-8")
    stack = parse(tmp_path, SERVER)
    size = attribute(by_address(stack)["aws_instance.Web"], "instance_type")
    assert (size.value, size.source) == ("m1", Source.VARIABLE)
    assert codes(stack) == []


def test_a_named_parameter_file_wins_and_a_broken_one_warns(tmp_path: Path) -> None:
    files = {
        "template.yaml": SERVER,
        "template.parameters.json": '{"Size": "beside"}',
        "env/prod.json": '[{"ParameterKey": "Size", "ParameterValue": "named"}]',
        "env/broken.json": '{"Size": {"nested": 1}}',
    }
    (tmp_path / "env").mkdir()
    var_files = (tmp_path / "env/prod.json", tmp_path / "env/broken.json")
    for path in var_files:
        path.write_text("{}")
    stack = parse(tmp_path, files, var_files=var_files)
    assert value(by_address(stack)["aws_instance.Web"], "instance_type") == "named"
    assert codes(stack) == ["parameter_file_unreadable"]


def test_two_parameter_files_that_fit_are_not_guessed_between(tmp_path: Path) -> None:
    files = {
        "template.yaml": SERVER,
        "template.parameters.json": '{"Size": "one"}',
        "template-params.json": '{"Size": "two"}',
    }
    stack = parse(tmp_path, files)
    assert value(by_address(stack)["aws_instance.Web"], "instance_type") == "t3.micro"
    assert codes(stack) == ["parameter_files_ambiguous"]


def test_a_secret_never_shows(tmp_path: Path) -> None:
    text = """
        Parameters:
          Password: {Type: String, NoEcho: true, Default: hunter2hunter2}
        Resources:
          Db:
            Type: AWS::RDS::DBInstance
            Properties:
              Engine: mysql
              DBInstanceClass: db.t3.micro
              AllocatedStorage: "20"
              MasterUserPassword: !Ref Password
              DBName: !Sub "x${Password}"
    """
    assert "hunter2" not in parse(tmp_path, text).model_dump_json()


def test_conditions_leave_resources_out(tmp_path: Path) -> None:
    text = """
        Parameters:
          Env: {Type: String, Default: dev}
          Extra: {Type: String}
        Conditions:
          Prod: !Equals [!Ref Env, prod]
          Extra: !Equals [!Ref Extra, "yes"]
        Resources:
          Gone: {Type: AWS::S3::Bucket, Condition: Prod}
          Maybe: {Type: AWS::S3::Bucket, Condition: Extra}
          Here: {Type: AWS::S3::Bucket}
    """
    stack = parse(tmp_path, text)
    assert sorted(by_address(stack)) == ["aws_s3_bucket.Here", "aws_s3_bucket.Maybe"]
    record = next(u for u in stack.unknowns if u.address == "cloudformation.aws_s3_bucket.Maybe")
    assert "condition Extra" in record.reason
    assert "Extra" in (record.variable or "") or record.depends_on_vars == ["Extra"]


def test_the_region_comes_from_the_zones(tmp_path: Path) -> None:
    text = """
        Resources:
          Subnet:
            Type: AWS::EC2::Subnet
            Properties: {VpcId: vpc-1, CidrBlock: 10.0.0.0/24, AvailabilityZone: ap-southeast-2b}
    """
    stack = parse(tmp_path, text, variables={})
    region = by_address(stack)["aws_subnet.Subnet"].placement.region
    assert (region.value, region.source) == ("ap-southeast-2", Source.DERIVED)


def test_an_open_region_is_one_question_not_one_per_resource(tmp_path: Path) -> None:
    text = "Resources: {A: {Type: AWS::S3::Bucket}, B: {Type: AWS::SQS::Queue}}\n"
    stack = parse(tmp_path, text, variables={})
    (record,) = stack.unknowns
    assert (record.address, record.variable, record.fillable) == (None, "AWS::Region", True)
    assert record.reason.startswith("the template does not name its region")


NESTED = {
    "main.yaml": """
        Resources:
          Net:
            Type: AWS::CloudFormation::Stack
            Properties:
              TemplateURL: ./net/vpc.yaml
              Parameters: {Cidr: 10.1.0.0/16}
          App:
            Type: AWS::CloudFormation::Stack
            Properties:
              TemplateURL: !Sub "https://${Bucket}.s3.amazonaws.com/v1/app.yaml"
              Parameters: {Vpc: !GetAtt Net.Outputs.VpcId}
        Parameters: {Bucket: {Type: String}}
    """,
    "net/vpc.yaml": """
        Parameters: {Cidr: {Type: String}}
        Resources: {Vpc: {Type: AWS::EC2::VPC, Properties: {CidrBlock: !Ref Cidr}}}
        Outputs: {VpcId: {Value: !Ref Vpc}}
    """,
    "app.yaml": """
        Parameters: {Vpc: {Type: String}, Size: {Type: String}}
        Resources:
          Group: {Type: AWS::EC2::SecurityGroup, Properties: {VpcId: !Ref Vpc}}
          Web: {Type: AWS::EC2::Instance, Properties: {InstanceType: !Ref Size, ImageId: ami-1}}
    """,
}


def test_nested_stacks_pass_values_both_ways(tmp_path: Path) -> None:
    stack = parse(tmp_path, NESTED)
    found = by_address(stack)
    assert sorted(found) == [
        "App.aws_instance.Web",
        "App.aws_security_group.Group",
        "Net.aws_vpc.Vpc",
    ]
    assert value(found["Net.aws_vpc.Vpc"], "cidr_block") == "10.1.0.0/16"
    links = {(e.source, e.target) for e in stack.edges if e.kind is EdgeKind.REFERENCE}
    assert links == {
        ("cloudformation.App.aws_security_group.Group", "cloudformation.Net.aws_vpc.Vpc")
    }
    size = next(u for u in stack.unknowns if u.attribute == "instance_type")
    assert size.reason == "nested stack App gets no value for Size"
    assert not size.fillable


def test_a_nested_template_that_is_missing_or_loops(tmp_path: Path) -> None:
    files = {
        "main.yaml": """
            Resources:
              Self: {Type: AWS::CloudFormation::Stack, Properties: {TemplateURL: main.yaml}}
              Gone: {Type: AWS::CloudFormation::Stack, Properties: {TemplateURL: gone.yaml}}
              Up: {Type: AWS::CloudFormation::Stack, Properties: {TemplateURL: ../../etc/passwd}}
              Queue: {Type: AWS::SQS::Queue}
        """
    }
    stack = parse(tmp_path / "stack", files)
    assert sorted(by_address(stack)) == ["aws_sqs_queue.Queue"]
    assert codes(stack) == [
        "nested_template_missing",
        "nested_template_missing",
        "nested_template_skipped",
    ]


def test_nested_stacks_that_multiply_stop(tmp_path: Path) -> None:
    files = {}
    for level in range(6):
        nested = {
            f"S{n}": {
                "Type": "AWS::CloudFormation::Stack",
                "Properties": {"TemplateURL": f"l{level + 1}.json"},
            }
            for n in range(9)
        }
        files[f"l{level}.json"] = json.dumps({"Resources": nested})
    files["l6.json"] = json.dumps({"Resources": {"Q": {"Type": "AWS::SQS::Queue"}}})
    stack = parse(tmp_path, files)
    assert codes(stack) == ["too_many_stacks"]
    assert len(stack.resources) < MAX_STACKS


def test_exports_link_the_templates_of_one_upload(tmp_path: Path) -> None:
    files = {
        "net.yaml": """
            Resources: {Vpc: {Type: AWS::EC2::VPC, Properties: {CidrBlock: 10.0.0.0/16}}}
            Outputs:
              Vpc: {Value: !Ref Vpc, Export: {Name: !Sub "${AWS::StackName}-VpcId"}}
        """,
        "app.yaml": """
            Parameters: {Net: {Type: String, Default: shop-net}}
            Resources:
              Group:
                Type: AWS::EC2::SecurityGroup
                Properties:
                  VpcId: {"Fn::ImportValue": !Sub "${Net}-VpcId"}
                  GroupName: !ImportValue nowhere
        """,
    }
    stack = parse(tmp_path, files)
    group = by_address(stack)["app.yaml:aws_security_group.Group"]
    assert group.placement.network_id.value == "cloudformation.net.yaml:aws_vpc.Vpc"
    assert attribute(group, "name").reason == (
        "exported by another stack as nowhere, which is not in the upload"
    )


def test_stack_sets_deploy_to_each_account_and_region(tmp_path: Path) -> None:
    files = {
        "main.yaml": """
            Resources:
              Trail:
                Type: AWS::CloudFormation::StackSet
                Properties:
                  StackSetName: trail
                  PermissionModel: SELF_MANAGED
                  TemplateURL: logs.yaml
                  StackInstancesGroup:
                    - DeploymentTargets: {Accounts: ["111122223333", "444455556666"]}
                      Regions: [us-east-1, eu-west-1]
        """,
        "logs.yaml": "Resources: {Logs: {Type: AWS::S3::Bucket}}\n",
    }
    found = by_address(parse(tmp_path, files))
    assert sorted((a, r.placement.region.value) for a, r in found.items()) == [
        ('Trail["111122223333/eu-west-1"].aws_s3_bucket.Logs', "eu-west-1"),
        ('Trail["111122223333/us-east-1"].aws_s3_bucket.Logs', "us-east-1"),
        ('Trail["444455556666/eu-west-1"].aws_s3_bucket.Logs', "eu-west-1"),
        ('Trail["444455556666/us-east-1"].aws_s3_bucket.Logs', "us-east-1"),
    ]


def test_one_broken_file_leaves_the_rest(tmp_path: Path) -> None:
    files = {
        "good.yaml": "Resources: {Queue: {Type: AWS::SQS::Queue}}\n",
        "bad.yaml": (
            "AWSTemplateFormatVersion: '2010-09-09'\n"
            "Resources:\n  A:\n    Type: AWS::S3::Bucket\n   Bad: [\n"
        ),
    }
    stack = parse(tmp_path, files)
    assert [r.type for r in stack.resources] == ["aws_sqs_queue"]
    (warning,) = stack.warnings
    assert warning.code == "template_unreadable"
    assert warning.message.startswith("bad.yaml was not read")
    assert warning.origin is not None
    assert warning.origin.line in (4, 5)


def test_types_without_a_mapping_and_other_providers(tmp_path: Path) -> None:
    text = """
        Transform: [MyMacro]
        Resources:
          New: {Type: AWS::Brandnew::Thing, Properties: {Size: 3, ApiKey: zq9secret}}
          Data: {Type: MongoDB::Atlas::Cluster}
          Mine: {Type: Custom::Seed, Properties: {ServiceToken: x}}
          Queue: {Type: AWS::SQS::Queue}
    """
    stack = parse(tmp_path, text)
    assert codes(stack) == ["macro_not_run", "unmapped_type", "unsupported_provider"]
    new = next(r for r in stack.resources if r.type == "AWS::Brandnew::Thing")
    assert value(new, "size") == 3
    assert "zq9secret" not in stack.model_dump_json()


def test_an_import_says_which_region_the_stack_is_in(tmp_path: Path) -> None:
    files = {
        "a-app.yaml": """
            Resources:
              Group:
                Type: AWS::EC2::SecurityGroup
                Properties: {VpcId: !ImportValue net-VpcId}
        """,
        "net.yaml": """
            Resources:
              Vpc: {Type: AWS::EC2::VPC, Properties: {CidrBlock: 10.0.0.0/16}}
              Subnet:
                Type: AWS::EC2::Subnet
                Properties:
                  VpcId: !Ref Vpc
                  CidrBlock: 10.0.0.0/24
                  AvailabilityZone: sa-east-1a
            Outputs: {Vpc: {Value: !Ref Vpc, Export: {Name: net-VpcId}}}
        """,
        "other.yaml": "Resources: {Queue: {Type: AWS::SQS::Queue}}\n",
    }
    found = by_address(parse(tmp_path, files, variables={}))
    regions = {a.partition(":")[0]: r.placement.region.value for a, r in found.items()}
    assert regions == {"a-app.yaml": "sa-east-1", "net.yaml": "sa-east-1", "other.yaml": None}


def test_a_loop_over_an_unknown_list_is_not_left_out_quietly(tmp_path: Path) -> None:
    text = """
        Transform: AWS::LanguageExtensions
        Parameters: {Names: {Type: CommaDelimitedList}}
        Resources:
          Fn::ForEach::Queues: [Name, !Ref Names, {"Queue${Name}": {Type: AWS::SQS::Queue}}]
          Topic: {Type: AWS::SNS::Topic}
    """
    stack = parse(tmp_path, text)
    assert list(by_address(stack)) == ["aws_sns_topic.Topic"]
    (warning,) = stack.warnings
    assert warning.message == (
        "template.yaml: loop Queues was not unrolled: parameter Names has no value"
    )
    given = {"AWS::Region": "eu-west-1", "Names": "a,b"}
    assert len(parse(tmp_path, text, variables=given).resources) == 3


def test_a_file_included_at_the_top_brings_its_sections(tmp_path: Path) -> None:
    head = "Transform:\n  - AWS::LanguageExtensions\n  - Name: AWS::Include\n    Parameters: "
    stack = parse(
        tmp_path,
        {
            "main.yaml": f"""{head}{{Location: !Sub "s3://bucket/${{AWS::Region}}/shared.yaml"}}
Resources:
  Own: {{Type: AWS::SQS::Queue, Properties: {{QueueName: !FindInMap [Names, own, name]}}}}
""",
            "ap-south-1/shared.yaml": """
                Mappings: {Names: {own: {name: jobs}}}
                Resources:
                  Address: {Type: AWS::EC2::EIP}
                """,
        },
    )
    assert codes(stack) == []
    found = by_address(stack)
    assert sorted(found) == ["aws_eip.Address", "aws_sqs_queue.Own"]
    assert value(found["aws_sqs_queue.Own"], "name") == "jobs"
