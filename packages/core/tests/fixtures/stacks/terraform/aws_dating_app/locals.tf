locals {
  name     = "dating-${var.environment}"
  vpc_cidr = "10.20.0.0/16"
  alb_ports = [80, 443]

  tags = {
    Project     = "dating-app"
    Environment = var.environment
  }
}
