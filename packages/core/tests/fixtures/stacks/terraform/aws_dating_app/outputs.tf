output "alb_dns_name" {
  value = aws_lb.api.dns_name
}

output "log_group_arns" {
  value = module.logs.arns
}
