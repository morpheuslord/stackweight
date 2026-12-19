provider "aws" {
  region = "us-east-1"
}
variable "create_bastion" {
  type    = bool
  default = false
}

variable "create_cache" {
  type    = bool
  default = true
}

resource "aws_instance" "bastion" {
  count         = var.create_bastion ? 1 : 0
  ami           = "ami-0123456789abcdef0"
  instance_type = "t3.micro"
}

resource "aws_elasticache_cluster" "cache" {
  count           = var.create_cache ? 1 : 0
  cluster_id      = "cache"
  engine          = "redis"
  node_type       = "cache.t3.micro"
  num_cache_nodes = 1
}
