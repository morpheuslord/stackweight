resource "aws_instance" "web" {
  instance_type = "m6i.large"

  root_block_device {
    volume_size = 100
    volume_type = "gp3"
  }
}
