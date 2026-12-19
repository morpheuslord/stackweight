provider "aws" {
  region = "us-east-1"
}
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "5.0.0"
  cidr    = "10.0.0.0/16"
}

module "cache" {
  source = "git::https://example.com/modules/cache.git?ref=v1.2.0"
  size   = "cache.t3.micro"
}

resource "aws_instance" "app" {
  ami           = "ami-0123456789abcdef0"
  instance_type = "t3.small"
  subnet_id     = module.cache.subnet_id
}
