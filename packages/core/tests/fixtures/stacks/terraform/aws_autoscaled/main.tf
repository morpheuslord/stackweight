# A shop's API that scales: a load balancer, API servers in an Auto Scaling group that follow
# their CPU, a queue with its own workers, and one PostgreSQL database.
provider "aws" {
  region = "ap-south-1"
}

resource "aws_lb" "web" {
  name               = "web"
  load_balancer_type = "application"
}

resource "aws_launch_template" "api" {
  name_prefix   = "api-"
  image_id      = "ami-0123456789abcdef0"
  instance_type = "m6i.large"
}

resource "aws_autoscaling_group" "api" {
  name             = "api"
  min_size         = 2
  max_size         = 6
  desired_capacity = 2

  launch_template {
    id = aws_launch_template.api.id
  }
}

resource "aws_autoscaling_policy" "api_cpu" {
  name                   = "api-cpu"
  autoscaling_group_name = aws_autoscaling_group.api.name
  policy_type            = "TargetTrackingScaling"

  target_tracking_configuration {
    target_value = 50

    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}

resource "aws_sqs_queue" "orders" {
  name = "orders"
}

resource "aws_instance" "worker" {
  count         = 1
  ami           = "ami-0123456789abcdef0"
  instance_type = "c6i.large"
}

resource "aws_db_instance" "main" {
  engine            = "postgres"
  instance_class    = "db.m6i.large"
  multi_az          = true
  allocated_storage = 200
  storage_type      = "gp3"
}
