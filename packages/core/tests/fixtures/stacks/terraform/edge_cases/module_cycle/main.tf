provider "aws" {
  region = "us-east-1"
}
module "again" {
  source = "./"
}

resource "aws_sns_topic" "alerts" {
  name = "alerts"
}
