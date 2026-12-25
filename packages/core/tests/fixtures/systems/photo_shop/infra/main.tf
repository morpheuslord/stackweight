# The base: the API, its database, the photos and the queue that says a photo arrived.
provider "aws" {
  region = "ap-south-1"
}

resource "aws_instance" "api" {
  count         = 2
  ami           = "ami-0f5ee92e2d63afc18"
  instance_type = "m6i.large"
  tags          = { Name = "shop-api-${count.index + 1}" }

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }
}

resource "aws_db_instance" "primary" {
  identifier        = "shop-primary"
  engine            = "postgres"
  engine_version    = "16"
  instance_class    = "db.m6i.large"
  multi_az          = true
  storage_type      = "gp3"
  allocated_storage = 100
}

resource "aws_s3_bucket" "media" {
  bucket = "shop-media"
}

resource "aws_sqs_queue" "events" {
  name = "shop-events"
}

output "events_queue_arn" {
  value = aws_sqs_queue.events.arn
}
