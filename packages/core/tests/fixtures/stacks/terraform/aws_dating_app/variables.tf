variable "region" {
  type    = string
  default = "eu-west-1"
}

variable "environment" {
  type    = string
  default = "staging"
}

variable "api_count" {
  type    = number
  default = 3
}

variable "api_instance_type" {
  type = string
}

variable "db" {
  type = object({
    instance_class    = optional(string, "db.t3.medium")
    allocated_storage = optional(number, 50)
    engine_version    = string
  })
}

variable "media_retention_days" {
  type        = number
  description = "Days before uploaded media moves out of the bucket."
}
