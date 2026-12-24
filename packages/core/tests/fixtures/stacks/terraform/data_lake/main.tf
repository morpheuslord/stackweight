# One of each AWS data lake service the catalog prices. Checked by hand in
# tests/estimate/test_data_lakes.py.
provider "aws" { region = "ap-south-1" }
resource "aws_athena_workgroup" "w" { name = "w" }
resource "aws_athena_capacity_reservation" "r" {
  name = "r"
  target_dpus = 24
}
resource "aws_glue_job" "etl" {
  name = "etl"
  role_arn = "arn:aws:iam::1:role/x"
  glue_version = "5.0"
  worker_type = "G.2X"
  number_of_workers = 5
  command { script_location = "s3://x/y.py" }
}
resource "aws_glue_job" "flex" {
  name = "flex"
  role_arn = "arn:aws:iam::1:role/x"
  glue_version = "6.0"
  worker_type = "G.1X"
  execution_class = "FLEX"
  number_of_workers = 10
  command { script_location = "s3://x/y.py" }
}
resource "aws_glue_crawler" "c" {
  name = "c"
  database_name = "d"
  role = "x"
}
resource "aws_redshift_cluster" "dw" {
  cluster_identifier = "dw"
  node_type = "ra3.xlplus"
  number_of_nodes = 2
}
resource "aws_redshift_cluster" "old" {
  cluster_identifier = "old"
  node_type = "dc2.large"
}
resource "aws_redshiftserverless_namespace" "n" { namespace_name = "n" }
resource "aws_redshiftserverless_workgroup" "s" {
  namespace_name = "n"
  workgroup_name = "s"
  base_capacity = 32
}
resource "aws_kinesis_stream" "p" {
  name = "p"
  shard_count = 4
}
resource "aws_kinesis_stream" "od" {
  name = "od"
  stream_mode_details { stream_mode = "ON_DEMAND" }
}
resource "aws_kinesis_firehose_delivery_stream" "f" {
  name = "f"
  destination = "extended_s3"
  extended_s3_configuration {
    role_arn = "x"
    bucket_arn = "y"
    data_format_conversion_configuration { enabled = true }
  }
}
resource "aws_kinesis_firehose_delivery_stream" "k" {
  name = "k"
  destination = "extended_s3"
  kinesis_source_configuration {
    kinesis_stream_arn = aws_kinesis_stream.p.arn
    role_arn = "x"
  }
}
resource "aws_emrserverless_application" "e" {
  name = "e"
  type = "spark"
  release_label = "emr-7.5.0"
  architecture = "ARM64"
}
