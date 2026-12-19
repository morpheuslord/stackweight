provider "aws" {
  region = "us-east-1"
}
locals {
  a = local.b
  b = local.a
  c = 1
}

resource "aws_security_group" "front" {
  name = "front"
  ingress {
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [aws_security_group.back.id]
  }
}

resource "aws_security_group" "back" {
  name        = "back"
  description = local.a
  ingress {
    from_port       = 8080
    to_port         = 8080
    protocol        = "tcp"
    security_groups = [aws_security_group.front.id]
  }
}
