variable "name_prefix" {
  type = string
}

variable "retention_days" {
  type    = number
  default = 14
}

variable "groups" {
  type = list(string)
}

resource "aws_cloudwatch_log_group" "this" {
  for_each = toset(var.groups)

  name              = "/${var.name_prefix}/${each.key}"
  retention_in_days = var.retention_days
}

output "arns" {
  value = [for group in aws_cloudwatch_log_group.this : group.arn]
}
