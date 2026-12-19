resource "aws_sqs_queue" "dr" {
  name = "dr-events"
}
