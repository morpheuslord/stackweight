/** A short service tag for a resource type, as drawn on diagram nodes ("RDS", "EC2"). */
const TAGS: [RegExp, string][] = [
  [/^aws_db_instance|^aws_rds/, "RDS"],
  [/^aws_instance$|^aws_launch_template|^aws_autoscaling/, "EC2"],
  [/^aws_lb$|^aws_alb$|^aws_lb_/, "ALB"],
  [/^aws_elb/, "ELB"],
  [/^aws_nat_gateway/, "NAT"],
  [/^aws_eip/, "EIP"],
  [/^aws_internet_gateway/, "IGW"],
  [/^aws_s3/, "S3"],
  [/^aws_cloudfront/, "CF"],
  [/^aws_wafv2|^aws_waf/, "WAF"],
  [/^aws_cloudwatch_metric_alarm/, "ALARM"],
  [/^aws_cloudwatch_log/, "LOG"],
  [/^aws_elasticache/, "CACHE"],
  [/^aws_lambda/, "λ"],
  [/^aws_sqs/, "SQS"],
  [/^aws_sns/, "SNS"],
  [/^aws_dynamodb/, "DDB"],
  [/^aws_ecs/, "ECS"],
  [/^aws_eks/, "EKS"],
  [/^aws_route53/, "R53"],
  [/^aws_vpc_endpoint/, "VPCE"],
  [/^aws_ebs|^aws_volume/, "EBS"],
  [/^aws_msk|^aws_kafka/, "MSK"],
  [/^google_compute_instance/, "GCE"],
  [/^google_sql/, "SQL"],
  [/^google_storage/, "GCS"],
  [/^google_container/, "GKE"],
  [/^google_composer/, "CMP"],
  [/^azurerm_(linux_|windows_)?virtual_machine/, "VM"],
  [/^azurerm_storage/, "BLOB"],
  [/^azurerm_.*sql/, "SQL"],
];

export function serviceTag(type: string): string {
  for (const [re, tag] of TAGS) if (re.test(type)) return tag;
  const part = type.split("_")[1] ?? type;
  return part.slice(0, 4).toUpperCase();
}
