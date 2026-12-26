provider "aws" { region = "eu-west-1" }
resource "aws_lb" "main" {
  name = "main"
  load_balancer_type = "application"
}
resource "aws_lb_target_group" "tg" {
  for_each = toset(["blue","green","api"])
  name = each.key
  port = 80
  protocol = "HTTP"
}
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port = 443
  protocol = "HTTPS"
  default_action {
    type = "forward"
    forward {
      target_group {
        arn = aws_lb_target_group.tg["blue"].arn
        weight = 90
      }
      target_group {
        arn = aws_lb_target_group.tg["green"].arn
        weight = 10
      }
    }
  }
}
resource "aws_lb_listener_rule" "api" {
  listener_arn = aws_lb_listener.https.arn
  priority = 10
  action {
    type = "forward"
    target_group_arn = aws_lb_target_group.tg["api"].arn
  }
  condition {
    path_pattern { values = ["/api/*"] }
  }
}
resource "aws_autoscaling_group" "blue" {
  min_size = 2
  max_size = 6
  target_group_arns = [aws_lb_target_group.tg["blue"].arn]
}
resource "aws_instance" "api" {
  count = 2
  instance_type = "m5.large"
}
resource "aws_lb_target_group_attachment" "api" {
  count = 2
  target_group_arn = aws_lb_target_group.tg["api"].arn
  target_id = aws_instance.api[count.index].id
}
