provider "aws" {
  region = "us-east-1"
}
variable "extra_ports" {
  type = list(number)
}

locals {
  ports = [22, 443]
}

resource "aws_security_group" "web" {
  name = "web"

  dynamic "ingress" {
    for_each = local.ports
    iterator = port
    content {
      from_port   = port.value
      to_port     = port.value
      protocol    = "tcp"
      cidr_blocks = ["10.0.0.0/8"]
    }
  }
}

resource "aws_security_group" "extra" {
  name = "extra"

  dynamic "ingress" {
    for_each = var.extra_ports
    content {
      from_port = ingress.value
      to_port   = ingress.value
      protocol  = "tcp"
    }
  }
}
