variable "size" {
  type = string
}

resource "aws_subnet" "cache" {
  vpc_id     = "vpc-0123456789abcdef0"
  cidr_block = "10.0.9.0/24"
}

resource "aws_elasticache_cluster" "this" {
  cluster_id      = "cache"
  engine          = "redis"
  node_type       = var.size
  num_cache_nodes = 1
}

output "subnet_id" {
  value = aws_subnet.cache.id
}
