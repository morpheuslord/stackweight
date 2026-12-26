resource "aws_autoscaling_attachment" "green" {
  autoscaling_group_name = aws_autoscaling_group.green.name
  lb_target_group_arn    = aws_lb_target_group.tg["green"].arn
}
resource "aws_autoscaling_group" "green" {
  min_size = 1
  max_size = 4
}
resource "aws_route53_zone" "main" {
  name = "example.com"
}
resource "aws_cloudfront_distribution" "site" {
  enabled = true
  aliases = ["www.example.com"]
  origin {
    origin_id   = "lb"
    domain_name = aws_lb.main.dns_name
  }
  origin {
    origin_id   = "files"
    domain_name = aws_s3_bucket.files.bucket_regional_domain_name
  }
  origin {
    origin_id   = "spare"
    domain_name = aws_s3_bucket.spare.bucket_regional_domain_name
  }
  origin_group {
    origin_id = "both"
    failover_criteria { status_codes = [500, 503] }
    member { origin_id = "files" }
    member { origin_id = "spare" }
  }
  default_cache_behavior {
    target_origin_id = "lb"
  }
  ordered_cache_behavior {
    path_pattern     = "/static/*"
    target_origin_id = "both"
  }
}
resource "aws_s3_bucket" "files" { bucket = "files-1" }
resource "aws_s3_bucket" "spare" { bucket = "spare-1" }
resource "aws_route53_record" "www" {
  zone_id = aws_route53_zone.main.zone_id
  name    = "www"
  type    = "A"
  alias {
    name                   = aws_cloudfront_distribution.site.domain_name
    zone_id                = aws_cloudfront_distribution.site.hosted_zone_id
    evaluate_target_health = false
  }
}
resource "aws_lb" "old" {
  name     = "old"
  internal = true
}
resource "aws_lb_listener" "old" {
  load_balancer_arn = aws_lb.old.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.tg["api"].arn
  }
}
resource "aws_route53_record" "app_new" {
  zone_id         = aws_route53_zone.main.zone_id
  name            = "app.example.com"
  type            = "CNAME"
  set_identifier  = "new"
  records         = [aws_lb.main.dns_name]
  health_check_id = "abc"
  weighted_routing_policy { weight = 1 }
}
resource "aws_route53_record" "app_old" {
  zone_id         = aws_route53_zone.main.zone_id
  name            = "app.example.com"
  type            = "CNAME"
  set_identifier  = "old"
  records         = [aws_lb.old.dns_name]
  health_check_id = "def"
  weighted_routing_policy { weight = 3 }
}
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type = "redirect"
    redirect {
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}
resource "aws_lb_listener_rule" "beta" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 5
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.tg["green"].arn
  }
  condition {
    http_header {
      http_header_name = "X-Beta"
      values           = ["yes*"]
    }
  }
}
resource "aws_lb_listener_rule" "office" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 7
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.tg["green"].arn
  }
  condition {
    path_pattern { values = ["/admin"] }
  }
  condition {
    source_ip { values = ["10.0.0.0/8"] }
  }
}
resource "aws_apigatewayv2_api" "items" {
  name          = "items"
  protocol_type = "HTTP"
}
resource "aws_apigatewayv2_route" "one" {
  api_id    = aws_apigatewayv2_api.items.id
  route_key = "GET /items/{id}"
  target    = "integrations/${aws_apigatewayv2_integration.read.id}"
}
resource "aws_apigatewayv2_route" "all" {
  api_id    = aws_apigatewayv2_api.items.id
  route_key = "ANY /{proxy+}"
  target    = "integrations/${aws_apigatewayv2_integration.lb.id}"
}
resource "aws_apigatewayv2_integration" "read" {
  api_id           = aws_apigatewayv2_api.items.id
  integration_type = "AWS_PROXY"
  integration_uri  = aws_lambda_function.read.invoke_arn
}
resource "aws_apigatewayv2_integration" "lb" {
  api_id           = aws_apigatewayv2_api.items.id
  integration_type = "HTTP_PROXY"
  integration_uri  = aws_lb_listener.old.arn
}
resource "aws_lambda_function" "read" {
  function_name = "read"
  handler       = "a.b"
  runtime       = "python3.12"
}
resource "aws_apigatewayv2_domain_name" "api" {
  domain_name = "items.example.com"
}
resource "aws_apigatewayv2_api_mapping" "api" {
  api_id      = aws_apigatewayv2_api.items.id
  domain_name = aws_apigatewayv2_domain_name.api.id
  stage       = "$default"
}
