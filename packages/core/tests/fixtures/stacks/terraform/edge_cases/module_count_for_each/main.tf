provider "aws" {
  region = "us-east-1"
}
module "worker" {
  source = "./modules/worker"
  count  = 2
  name   = "worker-${count.index}"
}

module "queue" {
  source   = "./modules/queue"
  for_each = toset(["orders", "emails"])
  name     = each.key
}
