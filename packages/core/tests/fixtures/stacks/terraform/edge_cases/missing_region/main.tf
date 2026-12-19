provider "aws" {
  profile = "default"
}

resource "aws_sqs_queue" "jobs" {
  name = "jobs"
}

resource "google_storage_bucket" "files" {
  name     = "files-bucket"
  location = "US"
}
