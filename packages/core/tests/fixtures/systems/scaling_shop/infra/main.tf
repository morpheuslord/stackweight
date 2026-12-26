# A shop in which every kind of thing scales: servers, pods and their nodes, tasks, a function,
# a serverless database, the readers of another one and a table.
provider "aws" {
  region = "us-east-1"
}

resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "a" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "us-east-1a"
}

resource "aws_subnet" "b" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.2.0/24"
  availability_zone = "us-east-1b"
}

resource "aws_lb" "web" {
  name               = "web"
  load_balancer_type = "application"
  subnets            = [aws_subnet.a.id, aws_subnet.b.id]
}

resource "aws_lb_target_group" "api" {
  name                          = "api"
  port                          = 8080
  protocol                      = "HTTP"
  vpc_id                        = aws_vpc.main.id
  load_balancing_algorithm_type = "least_outstanding_requests"
  deregistration_delay          = 120
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.web.arn
  port              = 443
  protocol          = "HTTPS"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

# -- servers ---------------------------------------------------------------------------------

resource "aws_launch_template" "api" {
  image_id      = "ami-0123456789abcdef0"
  instance_type = "m5.large"
}

resource "aws_autoscaling_group" "api" {
  name                = "api"
  min_size            = var.api_min
  max_size            = var.api_max
  desired_capacity    = var.api_min
  vpc_zone_identifier = [aws_subnet.a.id, aws_subnet.b.id]
  target_group_arns   = [aws_lb_target_group.api.arn]

  launch_template {
    id = aws_launch_template.api.id
  }
}

resource "aws_autoscaling_policy" "api_cpu" {
  name                      = "api-cpu"
  autoscaling_group_name    = aws_autoscaling_group.api.name
  policy_type               = "TargetTrackingScaling"
  estimated_instance_warmup = 120

  target_tracking_configuration {
    target_value = 55

    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}

resource "aws_autoscaling_schedule" "opening" {
  scheduled_action_name  = "opening"
  autoscaling_group_name = aws_autoscaling_group.api.name
  recurrence             = "0 7 * * *"
  min_size               = 4
  max_size               = var.api_max
  desired_capacity       = 4
}

resource "aws_autoscaling_schedule" "night" {
  scheduled_action_name  = "night"
  autoscaling_group_name = aws_autoscaling_group.api.name
  recurrence             = "0 23 * * *"
  min_size               = var.api_min
  max_size               = var.api_max
  desired_capacity       = 3
}

# -- pods and nodes --------------------------------------------------------------------------

resource "aws_eks_cluster" "shop" {
  name    = "shop"
  version = "1.35"
}

resource "aws_eks_node_group" "general" {
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m5.large"]
  subnet_ids     = [aws_subnet.a.id, aws_subnet.b.id]

  scaling_config {
    min_size     = 2
    desired_size = 2
    max_size     = 12
  }
}

# -- tasks -----------------------------------------------------------------------------------

resource "aws_ecs_cluster" "jobs" {
  name = "jobs"
}

resource "aws_ecs_task_definition" "images" {
  family                   = "images"
  requires_compatibilities = ["FARGATE"]
  cpu                      = 1024
  memory                   = 2048
  container_definitions    = "[]"
}

resource "aws_ecs_service" "images" {
  name            = "images"
  cluster         = aws_ecs_cluster.jobs.id
  task_definition = aws_ecs_task_definition.images.arn
  desired_count   = 1
  launch_type     = "FARGATE"
}

resource "aws_appautoscaling_target" "images" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${aws_ecs_cluster.jobs.name}/${aws_ecs_service.images.name}"
  min_capacity       = 1
  max_capacity       = 10
}

resource "aws_appautoscaling_policy" "images" {
  name               = "images-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.images.service_namespace
  scalable_dimension = aws_appautoscaling_target.images.scalable_dimension
  resource_id        = aws_appautoscaling_target.images.resource_id

  target_tracking_scaling_policy_configuration {
    target_value = 60

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}

# -- a function behind a queue ---------------------------------------------------------------

resource "aws_sqs_queue" "orders" {
  name = "orders"
}

resource "aws_lambda_function" "receipts" {
  function_name                  = "receipts"
  runtime                        = "python3.13"
  handler                        = "app.handler"
  memory_size                    = 512
  reserved_concurrent_executions = 60
}

resource "aws_lambda_event_source_mapping" "orders" {
  event_source_arn = aws_sqs_queue.orders.arn
  function_name    = aws_lambda_function.receipts.arn
  batch_size       = 1
}

# -- databases -------------------------------------------------------------------------------

resource "aws_rds_cluster" "orders" {
  cluster_identifier = "orders"
  engine             = "aurora-postgresql"
  engine_mode        = "provisioned"

  serverlessv2_scaling_configuration {
    min_capacity = 1
    max_capacity = 16
  }
}

resource "aws_rds_cluster_instance" "orders" {
  identifier         = "orders-1"
  cluster_identifier = aws_rds_cluster.orders.id
  instance_class     = "db.serverless"
  engine             = aws_rds_cluster.orders.engine
}

resource "aws_dynamodb_table" "sessions" {
  name           = "sessions"
  billing_mode   = "PROVISIONED"
  hash_key       = "id"
  read_capacity  = 40
  write_capacity = 20

  attribute {
    name = "id"
    type = "S"
  }
}

resource "aws_appautoscaling_target" "sessions_read" {
  service_namespace  = "dynamodb"
  scalable_dimension = "dynamodb:table:ReadCapacityUnits"
  resource_id        = "table/${aws_dynamodb_table.sessions.name}"
  min_capacity       = 40
  max_capacity       = 400
}

resource "aws_appautoscaling_policy" "sessions_read" {
  name               = "sessions-read"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.sessions_read.service_namespace
  scalable_dimension = aws_appautoscaling_target.sessions_read.scalable_dimension
  resource_id        = aws_appautoscaling_target.sessions_read.resource_id

  target_tracking_scaling_policy_configuration {
    target_value = 70

    predefined_metric_specification {
      predefined_metric_type = "DynamoDBReadCapacityUtilization"
    }
  }
}
