resource "aws_lb" "nlb" { load_balancer_type = "network" }
resource "aws_lb_target_group" "t" {
  port = 5432
  protocol = "TCP"
}
resource "aws_lb_listener" "tcp" {
  load_balancer_arn = aws_lb.nlb.arn
  port = 5432
  protocol = "TCP"
  default_action {
    type = "forward"
    target_group_arn = aws_lb_target_group.t.arn
  }
}
resource "aws_instance" "db" { instance_type = "m5.large" }
resource "aws_lb_target_group_attachment" "a" {
  target_group_arn = aws_lb_target_group.t.arn
  target_id = aws_instance.db.id
}
resource "aws_elb" "old" {
  name = "old"
  listener {
    lb_port = 80
    lb_protocol = "http"
    instance_port = 80
    instance_protocol = "http"
  }
}
resource "aws_autoscaling_group" "web" {
  min_size = 2
  max_size = 4
  load_balancers = [aws_elb.old.name]
}
resource "aws_api_gateway_rest_api" "api" { name = "api" }
resource "aws_api_gateway_resource" "items" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id = aws_api_gateway_rest_api.api.root_resource_id
  path_part = "items"
}
resource "aws_api_gateway_resource" "item" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id = aws_api_gateway_resource.items.id
  path_part = "{id}"
}
resource "aws_api_gateway_method" "get" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.item.id
  http_method = "GET"
  authorization = "NONE"
}
resource "aws_lambda_function" "f" {
  function_name = "f"
  memory_size = 512
}
resource "aws_api_gateway_integration" "get" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = aws_api_gateway_resource.item.id
  http_method = aws_api_gateway_method.get.http_method
  type = "AWS_PROXY"
  integration_http_method = "POST"
  uri = aws_lambda_function.f.invoke_arn
}
resource "aws_lambda_alias" "live" {
  name = "live"
  function_name = aws_lambda_function.f.function_name
  function_version = "3"
  routing_config { additional_version_weights = { "4" = 0.1 } }
}
