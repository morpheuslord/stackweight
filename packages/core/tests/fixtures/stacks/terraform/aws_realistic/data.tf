resource "aws_db_subnet_group" "db" {
  name       = "${var.name}-db"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

# Writes go to the Multi-AZ primary; most reads go to the replica.
resource "aws_db_instance" "primary" {
  identifier                  = "${var.name}-db-primary"
  engine                      = "postgres"
  engine_version              = "16"
  instance_class              = "db.m6i.large"
  allocated_storage           = 200
  storage_type                = "gp3"
  multi_az                    = true
  db_subnet_group_name        = aws_db_subnet_group.db.name
  vpc_security_group_ids      = [aws_security_group.db.id]
  username                    = "app"
  manage_master_user_password = true
  backup_retention_period     = 7
  skip_final_snapshot         = true
  tags                        = { role = "primary" }
}

resource "aws_db_instance" "replica" {
  identifier             = "${var.name}-db-replica"
  replicate_source_db    = aws_db_instance.primary.identifier
  engine                 = "postgres"
  instance_class         = "db.m6i.large"
  allocated_storage      = 200
  storage_type           = "gp3"
  vpc_security_group_ids = [aws_security_group.db.id]
  skip_final_snapshot    = true
  tags                   = { role = "replica" }
}

resource "aws_elasticache_subnet_group" "cache" {
  name       = "${var.name}-cache"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

resource "aws_elasticache_cluster" "cache" {
  cluster_id         = "${var.name}-cache"
  engine             = "redis"
  node_type          = "cache.m6g.large"
  num_cache_nodes    = 1
  subnet_group_name  = aws_elasticache_subnet_group.cache.name
  security_group_ids = [aws_security_group.cache.id]
}

resource "aws_s3_bucket" "uploads" {
  bucket = "${var.name}-uploads-example"
}

# Upload and order events for the workers, with a dead-letter queue.
resource "aws_sqs_queue" "jobs_dlq" {
  name                      = "${var.name}-jobs-dlq"
  message_retention_seconds = 1209600
  tags                      = { role = "dead-letter" }
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${var.name}-jobs"
  visibility_timeout_seconds = 120
  receive_wait_time_seconds  = 20
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.jobs_dlq.arn
    maxReceiveCount     = 5
  })
  tags = { role = "jobs" }
}
