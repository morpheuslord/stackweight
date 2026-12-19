provider "aws" {
  region = "us-east-1"
}
variable "instance_count" {
  type = number
}

resource "aws_instance" "api" {
  count         = var.instance_count
  ami           = "ami-0123456789abcdef0"
  instance_type = "t3.small"
  tags = {
    Name = "api-${count.index}"
  }
}
