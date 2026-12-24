# A small app spread over several platforms. Every price is checked by hand in
# tests/estimate/test_platforms.py.
terraform {
  required_providers {
    cloudflare   = { source = "cloudflare/cloudflare", version = "~> 5.0" }
    vercel       = { source = "vercel/vercel" }
    supabase     = { source = "supabase/supabase" }
    neon         = { source = "kislerdm/neon" }
    mongodbatlas = { source = "mongodb/mongodbatlas" }
    upstash      = { source = "upstash/upstash" }
  }
}

variable "account_id" {
  type    = string
  default = "0123456789abcdef0123456789abcdef"
}

resource "cloudflare_zone" "site" {
  account = { id = var.account_id }
  name    = "example.com"
}

resource "cloudflare_zone_subscription" "site" {
  zone_id   = cloudflare_zone.site.id
  frequency = "monthly"
  rate_plan = { id = "pro" }
}

resource "cloudflare_r2_bucket" "media" {
  account_id = var.account_id
  name       = "media"
  location   = "apac"
}

resource "cloudflare_workers_script" "edge" {
  account_id  = var.account_id
  script_name = "edge"
  content     = "export default { fetch() { return new Response('ok') } }"
}

resource "vercel_project" "web" {
  name            = "web"
  framework       = "nextjs"
  resource_config = { function_default_regions = ["bom1"] }
}

resource "supabase_project" "main" {
  organization_id   = "example-org"
  name              = "main"
  region            = "ap-south-1"
  instance_size     = "small"
  database_password = "not-a-real-password" # gitleaks:allow
}

resource "neon_project" "analytics" {
  name      = "analytics"
  region_id = "aws-ap-southeast-1"
  default_endpoint_settings {
    autoscaling_limit_min_cu = 0.5
    autoscaling_limit_max_cu = 2
  }
}

resource "mongodbatlas_advanced_cluster" "catalogue" {
  project_id   = "example-project"
  name         = "catalogue"
  cluster_type = "REPLICASET"
  replication_specs = [{
    region_configs = [{
      provider_name   = "AWS"
      region_name     = "AP_SOUTH_1"
      priority        = 7
      electable_specs = { instance_size = "M30", node_count = 3 }
    }]
  }]
}

resource "upstash_redis_database" "sessions" {
  database_name  = "sessions"
  region         = "global"
  primary_region = "ap-south-1"
  tls            = true
}
