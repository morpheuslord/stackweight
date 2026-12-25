provider "aws" {
  region = "ap-south-1"
}

resource "aws_eks_cluster" "store" {
  name    = "store"
  version = "1.35"
}

resource "aws_eks_node_group" "general" {
  cluster_name    = aws_eks_cluster.store.name
  node_group_name = "general"
  instance_types  = ["m7i.large"]

  scaling_config {
    min_size     = 2
    desired_size = 2
    max_size     = 20
  }
}
