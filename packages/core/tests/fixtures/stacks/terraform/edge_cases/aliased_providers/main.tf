provider "aws" {
  region = "us-east-1"
}
provider "aws" {
  alias  = "west"
  region = "us-west-2"
}

resource "aws_s3_bucket" "primary" {
  bucket = "primary-data"
}

resource "aws_s3_bucket" "replica" {
  provider = aws.west
  bucket   = "replica-data"
}

module "dr" {
  source = "./modules/dr"
  providers = {
    aws = aws.west
  }
}
