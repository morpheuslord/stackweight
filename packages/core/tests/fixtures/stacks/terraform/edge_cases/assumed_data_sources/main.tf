provider "aws" {
  region = "us-east-2"
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_availability_zones" "trimmed" {
  exclude_names = ["us-east-2c"]
}

data "aws_region" "current" {}

resource "aws_subnet" "a" {
  vpc_id            = "vpc-0123456789abcdef0"
  cidr_block        = "10.0.1.0/24"
  availability_zone = data.aws_availability_zones.available.names[1]
}

resource "aws_subnet" "b" {
  vpc_id            = "vpc-0123456789abcdef0"
  cidr_block        = "10.0.2.0/24"
  availability_zone = data.aws_availability_zones.trimmed.names[0]
}

resource "aws_sqs_queue" "jobs" {
  name = "jobs-${data.aws_region.current.region}"
}
