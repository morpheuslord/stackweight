provider "aws" {
  region = "us-east-1"
}
variable "buckets" {
  type = set(string)
}

resource "aws_s3_bucket" "logs" {
  for_each = var.buckets
  bucket   = "logs-${each.key}"
}
