variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "name" {
  type    = string
  default = "shop"
}

variable "api_count" {
  type    = number
  default = 4
}

variable "api_instance_type" {
  type    = string
  default = "m6i.large"
}

variable "worker_count" {
  type    = number
  default = 2
}

variable "worker_instance_type" {
  type    = string
  default = "c6i.large"
}

variable "ami_id" {
  type    = string
  default = "ami-0f58b397bc5c1f2e8"
}

variable "certificate_arn" {
  type    = string
  default = "arn:aws:acm:ap-south-1:111122223333:certificate/0f1e2d3c-4b5a-6978-8091-a2b3c4d5e6f7"
}
