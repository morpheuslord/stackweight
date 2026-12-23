resource "aws_db_subnet_group" "db" {
  name       = "test-db"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

resource "aws_db_instance" "primary" {
  identifier              = "test-db-primary"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = "db.t3.medium"
  allocated_storage       = 100
  storage_type            = "gp3"
  multi_az                = true
  db_subnet_group_name    = aws_db_subnet_group.db.name
  username                = "app"
  manage_master_user_password = true
  backup_retention_period = 7
  skip_final_snapshot     = true
}

resource "aws_elasticache_cluster" "cache" {
  cluster_id      = "test-cache"
  engine          = "redis"
  node_type       = "cache.t3.micro"
  num_cache_nodes = 1
}

resource "aws_s3_bucket" "uploads" {
  bucket = "stackweight-test-uploads-example"
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/test/api"
  retention_in_days = 30
}
