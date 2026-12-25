# A second deployment, with its own state: a function that makes the small sizes of a photo.
provider "aws" {
  region = "ap-south-1"
}

data "aws_sqs_queue" "events" {
  name = "shop-events"
}

resource "aws_lambda_function" "resize" {
  function_name = "shop-resize"
  runtime       = "python3.13"
  architectures = ["arm64"]
  handler       = "resize.handler"
  role          = "arn:aws:iam::123456789012:role/shop-resize"
  memory_size   = 1024
  timeout       = 30
}

resource "aws_lambda_event_source_mapping" "events" {
  event_source_arn = data.aws_sqs_queue.events.arn
  function_name    = aws_lambda_function.resize.arn
  batch_size       = 10
}
