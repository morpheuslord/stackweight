# API servers behind the load balancer and queue workers that make thumbnails and handle
# order events. Even instances run in zone a, odd ones in zone b.
resource "aws_instance" "api" {
  count                  = var.api_count
  ami                    = var.ami_id
  instance_type          = var.api_instance_type
  subnet_id              = count.index % 2 == 0 ? aws_subnet.private_a.id : aws_subnet.private_b.id
  vpc_security_group_ids = [aws_security_group.api.id]

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }

  tags = { Name = "${var.name}-api-${count.index}", role = "api" }
}

resource "aws_instance" "worker" {
  count                  = var.worker_count
  ami                    = var.ami_id
  instance_type          = var.worker_instance_type
  subnet_id              = count.index % 2 == 0 ? aws_subnet.private_a.id : aws_subnet.private_b.id
  vpc_security_group_ids = [aws_security_group.worker.id]

  root_block_device {
    volume_type = "gp3"
    volume_size = 50
  }

  tags = { Name = "${var.name}-worker-${count.index}", role = "worker" }
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/${var.name}/api"
  retention_in_days = 30
  tags              = { role = "api" }
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/${var.name}/worker"
  retention_in_days = 30
  tags              = { role = "worker" }
}
