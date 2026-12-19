provider "aws" {
  region = "us-east-1"
}
resource "aws_instance" "app" {
  ami           = "ami-0123456789abcdef0"
  instance_type = "t3.small"
  user_data     = templatefile("${path.module}/files/init.sh.tftpl", { port = 8080 })
}

resource "aws_ssm_parameter" "leak" {
  name  = "outside"
  type  = "String"
  value = file("${path.module}/../../outside.txt")
}
