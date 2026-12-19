module "logs" {
  source = "./modules/log_groups"

  name_prefix    = local.name
  retention_days = 30
  groups         = ["api", "alb"]
}
