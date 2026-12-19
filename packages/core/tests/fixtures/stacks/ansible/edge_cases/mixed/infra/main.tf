provider "aws" {
  region = "eu-west-1"
}

resource "aws_instance" "api" {
  ami           = "ami-0123456789abcdef0"
  instance_type = "t3.small"
}

resource "aws_sqs_queue" "jobs" {
  name = "jobs"
}
