terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

provider "aws" {
  region = "ap-south-1"
}

locals {
  zones = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
}

resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "private" {
  count             = 3
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet("10.0.0.0/16", 4, count.index)
  availability_zone = local.zones[count.index]
}

resource "aws_subnet" "public" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.200.0/24"
  availability_zone = "ap-south-1a"
}

resource "aws_eip" "nat" {
  domain = "vpc"
}

resource "aws_nat_gateway" "main" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public.id
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main.id
  }
}

resource "aws_route_table_association" "private" {
  count          = 3
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

resource "aws_iam_role" "cluster" {
  name               = "shop-cluster"
  assume_role_policy = "{}"
}

resource "aws_eks_cluster" "shop" {
  name     = "shop"
  version  = "1.35"
  role_arn = aws_iam_role.cluster.arn

  vpc_config {
    subnet_ids = aws_subnet.private[*].id
  }
}

resource "aws_eks_node_group" "general" {
  cluster_name    = aws_eks_cluster.shop.name
  node_group_name = "general"
  node_role_arn   = aws_iam_role.cluster.arn
  subnet_ids      = aws_subnet.private[*].id
  instance_types  = ["m7i.large"]
  disk_size       = 50

  scaling_config {
    desired_size = 3
    min_size     = 3
    max_size     = 10
  }
}

resource "aws_db_instance" "catalogue" {
  identifier        = "shop-db"
  engine            = "postgres"
  engine_version    = "16.4"
  instance_class    = "db.m7g.large"
  allocated_storage = 100
  storage_type      = "gp3"
  multi_az          = true
}
