# A shop whose app runs in AWS while much of what it uses does not: Cloudflare in front,
# a Vercel front end, Supabase, MongoDB Atlas and Upstash for data, R2 for images, and
# Stripe and a mail service called from code. Reports run in Athena over a lake in S3.
terraform {
  required_providers {
    aws          = { source = "hashicorp/aws", version = "~> 6.0" }
    cloudflare   = { source = "cloudflare/cloudflare", version = "~> 5.0" }
    mongodbatlas = { source = "mongodb/mongodbatlas" }
    supabase     = { source = "supabase/supabase" }
    upstash      = { source = "upstash/upstash" }
    vercel       = { source = "vercel/vercel" }
  }
}

provider "aws" {
  region = "ap-south-1"
}

variable "account_id" {
  type    = string
  default = "0123456789abcdef0123456789abcdef"
}

# Cloudflare: the zone, the proxied name of the load balancer, and images in R2.
resource "cloudflare_zone" "shop" {
  account = { id = var.account_id }
  name    = "shop.example"
}

resource "cloudflare_zone_subscription" "shop" {
  zone_id   = cloudflare_zone.shop.id
  frequency = "monthly"
  rate_plan = { id = "pro" }
}

resource "cloudflare_dns_record" "api" {
  zone_id = cloudflare_zone.shop.id
  name    = "api.shop.example"
  type    = "CNAME"
  content = aws_lb.api.dns_name
  proxied = true
  ttl     = 1
}

resource "cloudflare_r2_bucket" "images" {
  account_id = var.account_id
  name       = "shop-images"
  location   = "apac"
}

resource "vercel_project" "web" {
  name            = "shop-web"
  framework       = "nextjs"
  resource_config = { function_default_regions = ["bom1"] }
}

resource "aws_lb" "api" {
  name               = "api"
  load_balancer_type = "application"
  subnets            = aws_subnet.public[*].id
  security_groups    = [aws_security_group.edge.id]
}

resource "aws_lb_target_group" "api" {
  name     = "api"
  port     = 8080
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.api.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = "arn:aws:acm:ap-south-1:111122223333:certificate/example"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

resource "aws_lb_target_group_attachment" "api" {
  count            = 2
  target_group_arn = aws_lb_target_group.api.arn
  target_id        = aws_instance.api[count.index].id
}

resource "aws_instance" "api" {
  count                  = 2
  ami                    = "ami-0123456789abcdef0"
  instance_type          = "m7g.large"
  subnet_id              = aws_subnet.private[count.index].id
  vpc_security_group_ids = [aws_security_group.api.id]
  iam_instance_profile   = aws_iam_instance_profile.api.name
  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }
}

resource "aws_iam_role" "api" {
  name = "api"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }]
  })
}

resource "aws_iam_instance_profile" "api" {
  role = aws_iam_role.api.name
}

resource "aws_iam_role_policy" "api" {
  role = aws_iam_role.api.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sqs:SendMessage", Resource = aws_sqs_queue.orders.arn }]
  })
}

resource "aws_sqs_queue" "orders" {
  name = "orders"
}

# The order worker runs in the private subnets, so its calls to Stripe, Supabase and the
# mail service leave through the NAT gateway.
resource "aws_lambda_function" "orders" {
  function_name = "orders"
  role          = aws_iam_role.orders.arn
  runtime       = "python3.13"
  architectures = ["arm64"]
  handler       = "app.handler"
  filename      = "orders.zip"
  memory_size   = 512
  timeout       = 30
  vpc_config {
    subnet_ids         = aws_subnet.private[*].id
    security_group_ids = [aws_security_group.api.id]
  }
  environment {
    variables = {
      DATABASE_URL = "postgres://app@db.${supabase_project.main.id}.supabase.co:5432/postgres"
      PAYMENTS_URL = "https://api.stripe.com/v1"
      MAIL_HOST    = "api.resend.com"
      LOG_LEVEL    = "info"
    }
  }
}

resource "aws_lambda_event_source_mapping" "orders" {
  event_source_arn = aws_sqs_queue.orders.arn
  function_name    = aws_lambda_function.orders.arn
  batch_size       = 1
}

resource "aws_iam_role" "orders" {
  name = "orders"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "orders" {
  role = aws_iam_role.orders.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage"], Resource = aws_sqs_queue.orders.arn },
      { Effect = "Allow", Action = "s3:PutObject", Resource = "${aws_s3_bucket.lake.arn}/*" },
      { Effect = "Allow", Action = ["athena:StartQueryExecution", "athena:GetQueryResults"], Resource = aws_athena_workgroup.reports.arn },
    ]
  })
}

resource "supabase_project" "main" {
  organization_id   = "example-org"
  name              = "shop"
  region            = "ap-south-1"
  instance_size     = "small"
  database_password = "not-a-real-password" # gitleaks:allow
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

# The lake: order events as files in S3, read by Athena.
resource "aws_s3_bucket" "lake" {
  bucket = "shop-lake"
}

resource "aws_glue_catalog_database" "lake" {
  name = "shop"
}

resource "aws_athena_workgroup" "reports" {
  name = "reports"
  configuration {
    result_configuration {
      output_location = "s3://${aws_s3_bucket.lake.bucket}/results/"
    }
  }
}
