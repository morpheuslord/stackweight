# A shop in which the less usual things scale: tasks and the machines under them, functions that
# are kept ready, Jobs for messages, an app plan, throughput that is bought in units, database nodes.
provider "aws" {
  region = "us-east-1"
}

provider "azurerm" {
  features {}
}

provider "google" {
  region = "us-central1"
}

# -- tasks and the machines that a capacity provider starts for them ---------------------------

resource "aws_launch_template" "hosts" {
  name          = "hosts"
  instance_type = "m5.large"
}

resource "aws_autoscaling_group" "hosts" {
  name             = "hosts"
  min_size         = 1
  max_size         = 6
  desired_capacity = 1

  launch_template {
    id = aws_launch_template.hosts.id
  }
}

resource "aws_ecs_capacity_provider" "hosts" {
  name = "hosts"

  auto_scaling_group_provider {
    auto_scaling_group_arn = aws_autoscaling_group.hosts.arn

    managed_scaling {
      status          = "ENABLED"
      target_capacity = 100
    }
  }
}

resource "aws_ecs_cluster" "main" {
  name = "main"
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = [aws_ecs_capacity_provider.hosts.name]

  default_capacity_provider_strategy {
    capacity_provider = aws_ecs_capacity_provider.hosts.name
    weight            = 1
  }
}

resource "aws_ecs_task_definition" "web" {
  family                = "web"
  cpu                   = 1024
  memory                = 2048
  container_definitions = "[]"
}

resource "aws_ecs_service" "web" {
  name            = "web"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.web.arn
  desired_count   = 2
}

resource "aws_appautoscaling_target" "web" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.web.name}"
  min_capacity       = 2
  max_capacity       = 12
}

resource "aws_appautoscaling_policy" "web" {
  name               = "web-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  resource_id        = aws_appautoscaling_target.web.resource_id

  target_tracking_scaling_policy_configuration {
    target_value = 60

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}

# -- a function that keeps environments ready ---------------------------------------------------

resource "aws_lambda_function" "prices" {
  function_name = "prices"
  runtime       = "python3.13"
  handler       = "app.handler"
  memory_size   = 1024
  publish       = true
}

resource "aws_lambda_alias" "live" {
  name             = "live"
  function_name    = aws_lambda_function.prices.function_name
  function_version = aws_lambda_function.prices.version
}

resource "aws_lambda_provisioned_concurrency_config" "live" {
  function_name                     = aws_lambda_alias.live.function_name
  qualifier                         = aws_lambda_alias.live.name
  provisioned_concurrent_executions = 5
}

resource "aws_appautoscaling_target" "live" {
  service_namespace  = "lambda"
  scalable_dimension = "lambda:function:ProvisionedConcurrency"
  resource_id        = "function:prices:${aws_lambda_alias.live.name}"
  min_capacity       = 5
  max_capacity       = 60
}

resource "aws_appautoscaling_policy" "live" {
  name               = "prices-ready"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.live.service_namespace
  scalable_dimension = aws_appautoscaling_target.live.scalable_dimension
  resource_id        = aws_appautoscaling_target.live.resource_id

  target_tracking_scaling_policy_configuration {
    target_value = 0.7

    predefined_metric_specification {
      predefined_metric_type = "LambdaProvisionedConcurrencyUtilization"
    }
  }
}

# -- a queue whose messages each get a Job (k8s/reports.yaml) -----------------------------------

resource "aws_sqs_queue" "reports" {
  name = "reports"
}

# -- Azure: a plan with two apps' worth of rules, events and a container of data ----------------

resource "azurerm_service_plan" "site" {
  name                = "site"
  resource_group_name = "shop"
  location            = "westeurope"
  os_type             = "Linux"
  sku_name            = "P1v3"
  worker_count        = 1
}

resource "azurerm_linux_web_app" "site" {
  name                = "site"
  resource_group_name = "shop"
  location            = "westeurope"
  service_plan_id     = azurerm_service_plan.site.id
  site_config {}
}

resource "azurerm_monitor_autoscale_setting" "site" {
  name                = "site"
  resource_group_name = "shop"
  location            = "westeurope"
  target_resource_id  = azurerm_service_plan.site.id

  profile {
    name = "usual"

    capacity {
      minimum = 1
      maximum = 6
      default = 1
    }

    rule {
      metric_trigger {
        metric_name        = "CpuPercentage"
        metric_resource_id = azurerm_service_plan.site.id
        operator           = "GreaterThan"
        statistic          = "Average"
        time_aggregation   = "Average"
        time_grain         = "PT1M"
        time_window        = "PT5M"
        threshold          = 70
      }

      scale_action {
        direction = "Increase"
        type      = "ChangeCount"
        value     = "1"
        cooldown  = "PT5M"
      }
    }

    rule {
      metric_trigger {
        metric_name        = "CpuPercentage"
        metric_resource_id = azurerm_service_plan.site.id
        operator           = "LessThan"
        statistic          = "Average"
        time_aggregation   = "Average"
        time_grain         = "PT1M"
        time_window        = "PT5M"
        threshold          = 30
      }

      scale_action {
        direction = "Decrease"
        type      = "ChangeCount"
        value     = "1"
        cooldown  = "PT5M"
      }
    }
  }
}

resource "azurerm_eventhub_namespace" "clicks" {
  name                     = "clicks"
  resource_group_name      = "shop"
  location                 = "westeurope"
  sku                      = "Standard"
  capacity                 = 1
  auto_inflate_enabled     = true
  maximum_throughput_units = 8
}

resource "azurerm_cosmosdb_sql_container" "carts" {
  name                = "carts"
  resource_group_name = "shop"
  account_name        = "shop"
  database_name       = "shop"
  partition_key_paths = ["/id"]

  autoscale_settings {
    max_throughput = 4000
  }
}

# -- Google Cloud: database nodes ---------------------------------------------------------------

resource "google_spanner_instance" "stock" {
  name         = "stock"
  config       = "regional-us-central1"
  display_name = "stock"

  autoscaling_config {
    autoscaling_limits {
      min_nodes = 1
      max_nodes = 5
    }

    autoscaling_targets {
      high_priority_cpu_utilization_percent = 65
      storage_utilization_percent           = 90
    }
  }
}
