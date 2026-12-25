# Parse a CloudFormation or SAM stack

Stackweight reads AWS CloudFormation templates in YAML and JSON, and AWS SAM templates. It
evaluates the template itself. It never calls AWS, never deploys anything and never runs a
macro. Every resource becomes the same canonical type the Terraform parser uses
(`AWS::EC2::Instance` becomes `aws_instance`), so a template is priced, loaded and drawn like
any other stack.

For a CDK app, see [Parse a CDK app](cdk.md).

## Try it

Save this as `shop/web.yaml`: a load balancer, two servers and a database.

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  Environment:
    Type: String
    Default: staging
    AllowedValues: [staging, production]
  InstanceType:
    Type: String
    Default: t3.medium
  ImageId:
    Type: AWS::EC2::Image::Id
Conditions:
  IsProduction: !Equals [!Ref Environment, production]
Resources:
  Vpc:
    Type: AWS::EC2::VPC
    Properties: {CidrBlock: 10.0.0.0/16}
  SubnetA:
    Type: AWS::EC2::Subnet
    Properties:
      VpcId: !Ref Vpc
      CidrBlock: !Select [0, !Cidr [!GetAtt Vpc.CidrBlock, 2, 8]]
      AvailabilityZone: !Select [0, !GetAZs ""]
  SubnetB:
    Type: AWS::EC2::Subnet
    Properties:
      VpcId: !Ref Vpc
      CidrBlock: !Select [1, !Cidr [!GetAtt Vpc.CidrBlock, 2, 8]]
      AvailabilityZone: !Select [1, !GetAZs ""]
  LoadBalancer:
    Type: AWS::ElasticLoadBalancingV2::LoadBalancer
    Properties:
      Scheme: internet-facing
      Subnets: [!Ref SubnetA, !Ref SubnetB]
  Targets:
    Type: AWS::ElasticLoadBalancingV2::TargetGroup
    Properties:
      Port: 8080
      Protocol: HTTP
      VpcId: !Ref Vpc
      Targets: [{Id: !Ref ServerA}, {Id: !Ref ServerB}]
  Listener:
    Type: AWS::ElasticLoadBalancingV2::Listener
    Properties:
      LoadBalancerArn: !Ref LoadBalancer
      Port: 80
      Protocol: HTTP
      DefaultActions: [{Type: forward, TargetGroupArn: !Ref Targets}]
  ServerA: &server
    Type: AWS::EC2::Instance
    Properties: &settings
      ImageId: !Ref ImageId
      InstanceType: !Ref InstanceType
      SubnetId: !Ref SubnetA
      BlockDeviceMappings:
        - {DeviceName: /dev/xvda, Ebs: {VolumeType: gp3, VolumeSize: 30}}
      Tags: [{Key: role, Value: web}]
  ServerB:
    <<: *server
    Properties: {<<: *settings, SubnetId: !Ref SubnetB}
  DatabaseSubnets:
    Type: AWS::RDS::DBSubnetGroup
    Properties:
      DBSubnetGroupDescription: Both zones
      SubnetIds: [!Ref SubnetA, !Ref SubnetB]
  Database:
    Type: AWS::RDS::DBInstance
    Properties:
      Engine: postgres
      EngineVersion: "16"
      DBInstanceClass: !If [IsProduction, db.m6g.large, db.t4g.medium]
      AllocatedStorage: "100"
      StorageType: gp3
      MultiAZ: !If [IsProduction, true, false]
      DBSubnetGroupName: !Ref DatabaseSubnets
      MasterUsername: app
      ManageMasterUserPassword: true
      Tags: [{Key: role, Value: database}]
```

Parse it:

```console
$ stackweight parse shop --out shop.json
wrote shop.json: 12 resources, 4 unknowns, 0 warnings
```

Two things are missing, and the unknowns say so: the template does not name its region, and
the parameter `ImageId` has no value.

```text
the template does not name its region; give AWS::Region to price it
parameter ImageId has no value
```

Give both, and the stack can be priced. Fetch the list prices of the region once:

```console
$ stackweight prices fetch aws --region eu-west-1 \
    --service AmazonEC2 --service AmazonRDS --service AWSELB --service AmazonVPC \
    --service AWSSecretsManager --out aws.jsonl.gz
$ stackweight estimate shop --prices aws.jsonl.gz \
    --var AWS::Region=eu-west-1 --var ImageId=ami-0123456789abcdef0
RESOURCE                                 COMPONENT                     CATEGORY        QUANTITY  MONTHLY USD
cloudformation.aws_db_instance.Database  instance_hours                fixed           730 hour        50.37
cloudformation.aws_db_instance.Database  storage                       fixed       100 GB-month        12.70
cloudformation.aws_db_instance.Database  backup_storage                usage         0 GB-month         0.00
cloudformation.aws_db_instance.Database  secret_months                 hidden    1 secret-month         0.40
cloudformation.aws_instance.ServerA      instance_hours                fixed           730 hour        33.29
cloudformation.aws_instance.ServerA      cpu_credits                   usage                  -            -
cloudformation.aws_instance.ServerA      root_volume_storage           hidden       30 GB-month         2.64
cloudformation.aws_instance.ServerB      instance_hours                fixed           730 hour        33.29
cloudformation.aws_instance.ServerB      cpu_credits                   usage                  -            -
cloudformation.aws_instance.ServerB      root_volume_storage           hidden       30 GB-month         2.64
cloudformation.aws_lb.LoadBalancer       application_hours             fixed           730 hour        18.40
cloudformation.aws_lb.LoadBalancer       application_lcu               hidden                 -            -
cloudformation.aws_lb.LoadBalancer       load_balancer_node_addresses  hidden         1460 hour         7.30

Total: 161.02 USD per month
Range: 161.02 to 161.02 USD per month
Coverage: 88% of resources (1 priced, 1 with assumptions, 12 free, 2 not priced, 0 excluded)
Not priced:
  cloudformation.aws_instance.ServerA: unknown_input: usage figure cpu_credit_vcpu_hours_per_month is not set for cloudformation.aws_instance.ServerA
  cloudformation.aws_instance.ServerB: unknown_input: usage figure cpu_credit_vcpu_hours_per_month is not set for cloudformation.aws_instance.ServerB
  cloudformation.aws_lb.LoadBalancer (aws.lb_capacity_units): unknown_input: usage figure active_connections is not set ...
Prices: aws aws-20261225T080544Z-f482b14662d6
```

The template has a condition for production. Put the production values in a file next to the
template, `shop/web.parameters.json`:

```json
[
  {"ParameterKey": "Environment", "ParameterValue": "production"},
  {"ParameterKey": "InstanceType", "ParameterValue": "m6i.large"},
  {"ParameterKey": "ImageId", "ParameterValue": "ami-0123456789abcdef0"}
]
```

It is found by its name, so nothing else changes. The database is now an `m6g.large` in two
zones:

```console
$ stackweight estimate shop --prices aws.jsonl.gz --var AWS::Region=eu-west-1
RESOURCE                                 COMPONENT                     CATEGORY        QUANTITY  MONTHLY USD
cloudformation.aws_db_instance.Database  instance_hours                fixed           730 hour       256.96
cloudformation.aws_db_instance.Database  storage                       fixed       100 GB-month        25.40
cloudformation.aws_db_instance.Database  backup_storage                usage         0 GB-month         0.00
cloudformation.aws_db_instance.Database  secret_months                 hidden    1 secret-month         0.40
cloudformation.aws_instance.ServerA      instance_hours                fixed           730 hour        78.11
cloudformation.aws_instance.ServerA      root_volume_storage           hidden       30 GB-month         2.64
cloudformation.aws_instance.ServerB      instance_hours                fixed           730 hour        78.11
cloudformation.aws_instance.ServerB      root_volume_storage           hidden       30 GB-month         2.64
cloudformation.aws_lb.LoadBalancer       application_hours             fixed           730 hour        18.40
cloudformation.aws_lb.LoadBalancer       application_lcu               hidden                 -            -
cloudformation.aws_lb.LoadBalancer       load_balancer_node_addresses  hidden         1460 hour         7.30

Total: 469.96 USD per month
Range: 469.96 to 469.96 USD per month
Coverage: 100% of resources (1 priced, 3 with assumptions, 13 free, 0 not priced, 0 excluded)
Not priced:
  cloudformation.aws_lb.LoadBalancer (aws.lb_capacity_units): unknown_input: usage figure active_connections is not set ...
Prices: aws aws-20261225T080544Z-f482b14662d6
```

These are the AWS list prices of 25 December 2026. Yours will differ when AWS changes them.
Load definitions work as with any stack: see [Evaluate load and bottlenecks](load.md).

## Prepare an upload

Give `stackweight` a directory or a zip. In the web app, upload the zip as a scan. Put in:

- the templates, under any file name ending in `.yaml`, `.yml`, `.json` or `.template`;
- the templates that others nest or include;
- the parameter files, and `samconfig.toml` for a SAM app.

Function code, layers and build output are not needed. They are skipped if they are there.

A file is a template when it has `AWSTemplateFormatVersion`, or a `Resources` section whose
entries have an AWS type. A template that another one nests is read as part of it. Every other
template in the upload is a stack of its own, and all of them are estimated together. Leave out
templates that you do not deploy.

A template may be in the same upload as Terraform, Ansible or a CDK app.

## Parameters and region

A parameter gets its value from the last of these that has one:

1. its `Default` in the template;
2. `samconfig.toml` next to the template: `parameter_overrides`, `region` and `stack_name` of
   the `default` environment;
3. a parameter file next to the template whose name fits;
4. a file named with `--var-file`;
5. `--var Name=value`.

For a template `web.yaml`, the names that fit are `web.parameters.json`, `web-parameters.json`,
`web_parameters.json`, the same names with `params`, `parameter` or `param`, and `web.json` or
any of these names in a folder `parameters`, `params` or `config`. When there is none, a file
called `parameters.json` or `params.json` is used. The ending can also be `.yaml` or `.yml`.
When several files fit, none is used and a warning asks you to name one with `--var-file`. A
file for one environment, such as `web-prod.json`, is never picked by itself.

An upload in the web app has no command line. Put the parameter file into the zip under a name
that fits. To compare environments, upload one zip for each, or send one scan for each with the
[agent](agent.md):

```sh
stackweight agent scan ./shop --var-file production.json --var AWS::Region=eu-west-1
```

A parameter file can have any of these shapes, in JSON or YAML:

```yaml
# The AWS CLI's list
- ParameterKey: InstanceType
  ParameterValue: m6i.large
```

```yaml
# The strings "aws cloudformation deploy" takes
- InstanceType=m6i.large
```

```yaml
# A CodePipeline template configuration
Parameters:
  InstanceType: m6i.large
```

```yaml
# A plain map
InstanceType: m6i.large
AWS::Region: eu-west-1
```

`AWS::Region`, `AWS::AccountId` and `AWS::StackName` can be given like parameters, on the
command line or in a file. Without a region, Stackweight takes it from the zones the template
names (`eu-west-1a`) or from a stack whose exports it imports. If neither is there, the region
is one unknown for the whole stack. In the web app, fill it in on the Unknowns list, and every
resource gets it.

A parameter without a value is an unknown with the parameter's name. Its reason lists the
allowed values, if the template does. The value of a `NoEcho` parameter is shown as `***`
everywhere. It is still used to decide conditions.

## What is read

| Part | What Stackweight does |
|---|---|
| `Ref`, `Fn::GetAtt`, `Fn::Sub`, `Fn::Join`, `Fn::Split`, `Fn::Select`, `Fn::FindInMap`, `Fn::If`, `Fn::Cidr`, `Fn::Base64`, in the long and the short form | Evaluated |
| `Fn::Equals`, `Fn::And`, `Fn::Or`, `Fn::Not`, `Condition` | Evaluated. A resource whose condition is false is left out. When the condition depends on a missing value, the resource is kept and marked conditional |
| `Fn::GetAZs` | The zones `a`, `b` and `c` of the region, marked as an assumption: the real list belongs to the account |
| `Fn::ImportValue`, `Fn::GetStackOutput` | Followed to the template in the upload that exports the value |
| `Fn::ForEach`, `Fn::Length`, `Fn::ToJsonString`, default values in `Fn::FindInMap` | Evaluated, as the `AWS::LanguageExtensions` transform does |
| `AWS::Include` | The file is put in place when it is in the upload |
| Nested stacks (`AWS::CloudFormation::Stack`) | Read with their parameters and outputs. The template is found by its path, or by the end of its S3 address |
| Stack sets with `StackInstancesGroup` | One copy for each account and region named |
| SAM (`AWS::Serverless-2016-10-31`) | Expanded into the resources SAM makes, see below |
| `{{resolve:ssm:...}}`, `{{resolve:secretsmanager:...}}`, SSM parameter types | Unknown until deployed. The store is not asked |
| Other macros, custom resources | Not run. A macro gives a warning |
| `Rules`, `Metadata`, `DeletionPolicy`, `UpdatePolicy` | They do not change the cost and are not used |

More than 300 AWS resource types are mapped. The mapping files name the official page of each:
see [Mapping files](../reference/catalog.md#mapping-files). An AWS type that has no mapping
is still shown in the graph with its settings, and a warning says that it is not priced. It is
never counted as 0.

### SAM

`AWS::Serverless::Function`, `Api`, `HttpApi`, `WebSocketApi`, `SimpleTable`, `LayerVersion`,
`StateMachine`, `Application`, `Connector`, `GraphQLApi` and `CapacityProvider` are expanded
with `Globals` applied. This includes the implicit APIs, the role and the policies of each
function, versions and aliases with provisioned concurrency, function URLs, dead-letter queues
and failure destinations. Each event becomes the resource that sends it: an event source mapping
for SQS, Kinesis, DynamoDB, MSK and MQ, a rule or schedule, a topic subscription, a log
subscription, or a notification on the bucket.

The ids are the ones SAM gives, so `!Ref ServerlessRestApi` works. Run `sam build` only if you
want to: the source template is enough, and the copy in `.aws-sam` is ignored when the source
is there.

```console
$ stackweight parse packages/core/tests/fixtures/stacks/cloudformation/serverless_app --out app.json
wrote app.json: 29 resources, 0 unknowns, 0 warnings
```

## Addresses

An address is the word `cloudformation`, the canonical type and the logical id:

| Template | Address |
|---|---|
| `Web` in the only template | `cloudformation.aws_instance.Web` |
| `Web` in the nested stack `App` | `cloudformation.App.aws_instance.Web` |
| `Web` in `app.yaml`, one of several templates | `cloudformation.app.yaml:aws_instance.Web` |
| The second target listed in the target group `Web` | `cloudformation.aws_lb_target_group_attachment.Web[1]` |
| `Logs` in a stack set, for one account and region | `cloudformation.Trail["111122223333/eu-west-1"].aws_s3_bucket.Logs` |

Use them in scenarios and load definitions. Selectors with a type and tags work too, and do not
change when a logical id does.

## What stays unknown, and what to do

| Message | What to do |
|---|---|
| `the template does not name its region; give AWS::Region to price it` | Add `--var AWS::Region=...`, or fill it in on the Unknowns list |
| `parameter X has no value` | Add it to a parameter file or give `--var X=...` |
| `created only when condition X holds: ...` | Give the parameter the condition reads |
| `exported by another stack as X, which is not in the upload` | Add the template that exports it |
| `known after apply: ...` | Nothing: AWS decides the value while deploying. The link to the resource is kept |

Problems with files are warnings. The rest of the stack is still read.

| Warning | Meaning |
|---|---|
| `template_unreadable` | The file is not valid. The message names the file and the line |
| `nested_template_missing` | The template of a nested stack is not in the upload, so its resources are not counted |
| `included_file_missing` | The same for `AWS::Include` |
| `parameter_files_ambiguous` | Several parameter files fit. Name one with `--var-file` |
| `parameter_file_unreadable` | A parameter file has none of the shapes above |
| `unknown_parameter` | `--var` names a parameter that no template has |
| `macro_not_run` | What the macro would add or change is not counted. Upload the processed template instead (`aws cloudformation get-template --template-stage Processed`) |
| `loop_not_read` | A `Fn::ForEach` runs over a list that is not known |
| `stack_set_targets`, `stack_set_accounts` | The stack set names no regions, or names organisation units. One account is counted for a unit |
| `nested_template_skipped`, `too_many_stacks`, `too_many_loop_items` | A limit was passed, or a template nests itself |
| `modules_not_read` | The template has a `Modules` section. Upload the packaged template |
| `unmapped_type` | An AWS type this version cannot price |
| `unsupported_provider` | A type of another vendor from the CloudFormation registry |

## Limits

A template can be up to 5 MiB. An upload can deploy up to 500 stacks, nested up to 10 deep, and
its loops can make up to 20,000 entries. Past a limit, a warning says what was left out.
A template with 5,000 resources is read in a few seconds.

## Same stack, same estimate

`packages/core/tests/fixtures/stacks/cloudformation/aws_realistic` and
`.../terraform/aws_realistic` hold one web shop written both ways, and `aws_test_stack` a smaller
stack. A test requires the same resources, links, placement, priced attributes, estimate line by
line and load evaluation from both. See [A realistic example](realistic-example.md).
