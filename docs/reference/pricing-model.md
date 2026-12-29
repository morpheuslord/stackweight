# How cloud prices are built

This page explains, in plain language, what AWS, Azure, Google Cloud and the platforms
around them charge for, and which
charges move with load. It is the background for the estimate engine and for the list of
known gaps on [Pricing gaps](pricing-gaps.md). Prices change: the figures here are examples
read from the providers' pages and Stackweight's own price snapshots in December 2026, not
a price list. The estimate always uses the snapshot it was run against.

## Three kinds of charge

Every line on a cloud bill is one of three kinds.

| Kind | What sets the amount | Examples |
| --- | --- | --- |
| Provisioned | What you deployed and for how long, whether it is used or not | VM and database instance hours, cache node hours, disks by provisioned size, load balancer hours, NAT gateway hours, public IPv4 addresses, provisioned IOPS and throughput |
| Accumulated | How much data you keep, measured per GB-month | Object storage, backups beyond the free allowance, snapshots, log storage, DynamoDB and Cosmos DB storage |
| Usage | How much work passes through | Requests, GB transferred or processed, GB of logs ingested, compute-seconds of serverless functions, load balancer capacity units, queue requests, key and DNS queries |

### Does load only move network, storage and serverless charges?

Mostly, but not only. Load drives every usage charge in the table above, and that includes
some that are neither network, storage nor serverless:

- **Load balancer capacity units.** An application load balancer charges per hour for the
  largest of new connections, active connections, GB processed and rule evaluations.
- **Requests to managed services.** CDN requests, S3 GET and PUT, SQS and SNS requests, API
  Gateway calls, KMS and Secrets Manager calls, DNS queries.
- **Log and metric ingestion.** Every request that writes a log line adds to the GB ingested.
- **Burstable instances.** T-family instances in unlimited mode charge for CPU credits above
  their baseline, so CPU load turns into a charge on a provisioned instance.
- **Autoscaling.** An autoscaling group's instance hours follow load, even though each
  instance is priced by the hour.
- **Aurora standard I/O and DynamoDB on-demand.** Database work is billed per request.

Two more things link load to the "fixed" part of the bill:

- **Data accumulates.** Stored bytes are load times time: a shop that stores every upload
  grows its bucket every month, and backups grow with it. A one-off figure is right for one
  month only.
- **Capacity follows load.** The bill for a fixed fleet does not change with load, but the
  fleet you need does. Stackweight's load evaluation reports bottlenecks and upsizes; the
  estimate prices what the code declares.

## Billing granularity and minimums

| Service | Granularity | Minimum |
| --- | --- | --- |
| AWS EC2 (Linux, Windows, RHEL, Ubuntu) | per second | 60 seconds |
| AWS EC2 (other operating systems) | per hour | 1 hour |
| AWS RDS instances | per second | 10 minutes |
| AWS Lambda | per 1 ms of duration, per request | none |
| AWS S3 Standard-IA, One Zone-IA | GB-month | 30 days and 128 KB per object |
| AWS S3 Glacier classes | GB-month | 90 or 180 days |
| Azure VMs | per second | none stated |
| Azure Blob cool, cold, archive | GB-month | 30, 90 and 180 days (early deletion fee) |
| Google Compute Engine | per second | 1 minute |
| Google Cloud Storage Nearline, Coldline, Archive | GB-month | 30, 90 and 365 days |

A month is not always 730 hours: it is 672 to 744. Stackweight uses 730 (the yearly
average) unless you set the hours of the month, so a 31-day month bills about 2% more than the
default estimate and February about 8% less
([Hours in the month](../getting-started/estimate.md#hours-in-the-month)).

Volume tiers and free allowances are worked out on the account's total use of each price,
not per resource: Stackweight sums the line items on one price before it runs the tiers.

## AWS

### Provisioned

| Resource | Charged for | Notes |
| --- | --- | --- |
| EC2 instance | instance hours by type, operating system and tenancy | Root and data EBS volumes are billed separately. |
| EBS volume | GB-month provisioned; gp3 IOPS above 3,000 and throughput above 125 MB/s; io1/io2 IOPS | Billed on size, not on data written. |
| RDS instance | instance hours; storage GB-month; provisioned IOPS | A Multi-AZ instance (one standby) is priced at twice the Single-AZ rate for both instance hours and storage. A Multi-AZ DB cluster (two readable standbys) has its own rates. |
| ElastiCache node | node hours by type and engine | Valkey nodes cost less than Redis OSS nodes of the same size. |
| Application / network load balancer | hours, plus capacity units (usage) | |
| NAT gateway | hours, plus GB processed (usage) | One gateway per zone is the usual design. |
| EKS cluster | $0.10 per hour in standard support, $0.60 in extended support | A provisioned control plane adds its own hourly price. |
| MSK cluster | broker hours; disks and provisioned throughput of Standard brokers | Express brokers pay for data written and stored instead of disks. |
| Dedicated host | the whole machine per hour, by family | Instances on it are not billed again; their disks are. |
| Cloud WAN | core network edges and attachments per hour, plus GB processed | |
| WAF web ACL | per ACL, rule and million requests; bot control and account protection extra | On 1 February 2027 AWS replaces the fees for ACLs and rules with an hourly price for each protected resource. |
| Public IPv4 address | $0.005 per hour per address, in use or idle | Covers Elastic IPs, instance public IPs and each zone node of an internet-facing load balancer. |
| KMS key | per key-month, plus requests | |
| Secrets Manager secret | per secret-month, plus API calls | RDS-managed master passwords create one. |
| Route 53 hosted zone | per zone-month, plus queries | Alias queries to AWS resources are free. |

### Accumulated

| Resource | Charged for | Notes |
| --- | --- | --- |
| S3 | GB-month by storage class, in volume tiers (first 50 TB, next 450 TB, over 500 TB) | Minimum durations and object sizes for the infrequent access and Glacier classes. |
| RDS backups | GB-month beyond the free allowance | Backup storage up to 100% of the provisioned database storage in a region is free. |
| EBS snapshots | GB-month of changed blocks | |
| CloudWatch Logs | GB-month of compressed archived logs | Retention decides the steady state. |

### Usage

| Resource | Charged for | Notes |
| --- | --- | --- |
| CloudFront | GB out to viewers, in tiers by edge geography; HTTP and HTTPS requests per 10,000; GB sent to the origin (POST, PUT, uploads) | Origin fetches from AWS origins (S3, EC2, ELB) are free. Data sent to the origin is not: $0.160 per GB from India. |
| Internet egress | GB out, in tiers | 100 GB per month free, pooled across services and regions. |
| Cross-zone transfer | $0.01 per GB in each direction | EC2 to RDS, ElastiCache or EC2 in another zone, EC2 to a NAT gateway in another zone, a Lambda function in a VPC to its database or cache, and a network load balancer with cross-zone load balancing. Free: Multi-AZ replication, ALB to targets, VPC endpoints, services without zones (S3, SQS, DynamoDB, Kinesis, CloudWatch Logs and others). |
| NAT gateway | GB processed, both directions | Includes traffic to S3, DynamoDB, SQS, CloudWatch Logs and the like when there is no VPC endpoint. A gateway endpoint for S3 or DynamoDB is free. |
| ALB capacity units | LCU-hours: max of new connections / 25 per s, active connections / 3,000, GB processed per hour / 1 (EC2 targets), rule evaluations / 1,000 per s | Each hour is billed on its own maximum. Rule evaluations count rules beyond the first 10. |
| S3 requests | PUT, COPY, POST, LIST and GET per 1,000 | Transfer to CloudFront is free. |
| SQS | requests per million; each 64 KB of payload is one request | First 1 million requests per month free. |
| CloudWatch Logs | GB ingested (Standard or Infrequent Access class), Logs Insights GB scanned | 5 GB per month free across ingestion, storage and scans. Vended logs are tiered. |
| Lambda | requests per million and GB-seconds | 1 million requests and 400,000 GB-seconds per month free, but not for a function with provisioned concurrency. Arm costs less. |
| DynamoDB | on-demand read and write request units, or provisioned capacity hours | One read unit covers 4 KB strongly consistent (half for eventually consistent); one write unit covers 1 KB. 25 GB storage free. |
| KMS | requests per 10,000 | 20,000 requests per month free. Requests with elliptic curve and large RSA keys cost five times as much and have no free part. |
| Route 53 | queries per million | |

### Extended support

An engine or Kubernetes version keeps running after its standard support ends, and AWS then bills
extended support for it: per cluster hour (EKS), per vCPU hour (RDS, Aurora, DocumentDB), or as a
share of the node price (ElastiCache). The rate rises in the third year for most engines.
Stackweight holds the end dates of every version and compares them with the day of the price
snapshot. When a cluster or database pays it, "Could save" shows what an upgrade takes off.

### Discounts and free tiers

- **Savings Plans and Reserved Instances** cut compute hours by up to about 72% for a one- or
  three-year commitment. **Spot** cuts up to 90% with interruptions. Stackweight shows
  commitments as separate negative lines. The rates of Reserved Instances and of Compute Savings
  Plans come from the price list; for other plans you give the percentage they save
  ([Commitments](../getting-started/estimate.md#commitments)).
- **Always-free allowances** apply to every account every month: CloudFront 1 TB out and 10
  million requests, internet egress 100 GB, SQS 1 million requests, CloudWatch 5 GB of logs, 10
  alarms and 3 dashboards, Lambda 1 million requests and 400,000 GB-seconds, Step Functions 4,000
  transitions, KMS 20,000 requests and others. They are pooled per account, not per resource. Stackweight takes each off once, as its own line (project
  setting "Apply free allowances").
- **New-account free tier.** Accounts created from 15 July 2025 get credits instead of the
  older 12-month free tier. Stackweight leaves both out unless you say how much credit falls in
  the month ([Credits](../getting-started/estimate.md#credits)).
- **CloudFront flat-rate plans** (Free, Pro $15, Business $200, Premium $1,000 per month per
  distribution, with request and data allowances and no overage charges) are an alternative
  to pay-as-you-go pricing for many sites.

Sources: [EC2 on-demand pricing](https://aws.amazon.com/ec2/pricing/on-demand/),
[EBS pricing](https://aws.amazon.com/ebs/pricing/),
[VPC pricing (NAT gateway, public IPv4)](https://aws.amazon.com/vpc/pricing/),
[Elastic Load Balancing pricing](https://aws.amazon.com/elasticloadbalancing/pricing/),
[RDS pricing](https://aws.amazon.com/rds/pricing/),
[RDS for PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/),
[ElastiCache pricing](https://aws.amazon.com/elasticache/pricing/),
[S3 pricing](https://aws.amazon.com/s3/pricing/),
[CloudFront pay-as-you-go pricing](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/),
[CloudFront flat-rate plans](https://aws.amazon.com/cloudfront/pricing/),
[SQS pricing](https://aws.amazon.com/sqs/pricing/),
[CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/),
[Lambda pricing](https://aws.amazon.com/lambda/pricing/),
[DynamoDB pricing](https://aws.amazon.com/dynamodb/pricing/),
[KMS pricing](https://aws.amazon.com/kms/pricing/),
[Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/),
[Route 53 pricing](https://aws.amazon.com/route53/pricing/),
[Savings Plans pricing](https://aws.amazon.com/savingsplans/pricing/),
[AWS Free Tier](https://aws.amazon.com/free/).

## Azure

| Resource | Provisioned | Accumulated | Usage |
| --- | --- | --- | --- |
| Virtual machines and scale sets | instance hours by size and OS | | |
| Managed disks | per disk per month by size tier (P10, E10, S10 and so on), rounded up to the next one; Premium SSD v2 and Ultra by GB, IOPS and throughput | snapshots by GB-month | Standard HDD and SSD transactions per 10,000 |
| Public IP | Standard static IPv4 per hour | | |
| NAT gateway | hours | | GB processed |
| Load Balancer (Standard) | rules per hour (first five priced together) | | GB processed |
| Application Gateway v2 | fixed hours; each instance of the minimum reserves 10 capacity units | | capacity units per hour above that |
| Front Door | base fee per profile per month | | requests, GB to clients, GB to origin |
| Blob storage | | GB-month by tier, with early deletion for cool, cold and archive | operations per 10,000, retrieval per GB |
| PostgreSQL flexible server | vCore hours, storage GB-month; zone-redundant HA doubles both; extended support per vCore for old versions | backups beyond 100% of provisioned storage | |
| Azure Cache for Redis | instance hours by tier and size | | |
| Cosmos DB | provisioned or autoscale RU/s hours in every region, 400 RU/s when nothing is set; one free tier account gets 1,000 RU/s and 25 GB | GB-month | serverless request units |
| Functions (Consumption, Flex) | Flex always-ready instances | | executions and GB-seconds; 1 million executions and 400,000 GB-seconds free |
| Log Analytics | commitment tiers | retention beyond the included period | GB ingested; 5 GB per billing account per month free |
| Bandwidth | | | internet egress in tiers, first 100 GB per month free; inter-region transfer, at a higher price from North America and Europe to other continents |

Transfer between availability zones in one Azure region is not charged at the time of
writing; check the bandwidth page before relying on that. Reservations, savings plans and
spot VMs work as on AWS.

Sources: [Linux VM pricing](https://azure.microsoft.com/pricing/details/virtual-machines/linux/),
[Managed disks pricing](https://azure.microsoft.com/pricing/details/managed-disks/),
[IP address pricing](https://azure.microsoft.com/pricing/details/ip-addresses/),
[NAT gateway pricing](https://azure.microsoft.com/pricing/details/azure-nat-gateway/),
[Load Balancer pricing](https://azure.microsoft.com/pricing/details/load-balancer/),
[Application Gateway pricing](https://azure.microsoft.com/pricing/details/application-gateway/),
[Front Door pricing](https://azure.microsoft.com/pricing/details/frontdoor/),
[Blob storage pricing](https://azure.microsoft.com/pricing/details/storage/blobs/),
[PostgreSQL flexible server pricing](https://azure.microsoft.com/pricing/details/postgresql/flexible-server/),
[Azure Cache for Redis pricing](https://azure.microsoft.com/pricing/details/cache/),
[Cosmos DB pricing](https://azure.microsoft.com/pricing/details/cosmos-db/),
[Functions pricing](https://azure.microsoft.com/pricing/details/functions/),
[Azure Monitor pricing](https://azure.microsoft.com/pricing/details/monitor/),
[Bandwidth pricing](https://azure.microsoft.com/pricing/details/bandwidth/).

## Google Cloud

| Resource | Provisioned | Accumulated | Usage |
| --- | --- | --- | --- |
| Compute Engine | vCPU and memory hours by machine family; paid image licences; GPUs and local SSDs | | |
| Persistent Disk, Hyperdisk | GB-month provisioned; Hyperdisk IOPS and throughput | snapshots by GB-month | |
| External IPv4 | per hour for each in-use or reserved address | | |
| Cloud NAT | gateway hours per VM up to 32 VMs, then one flat price | | GB processed |
| Cloud Load Balancing | forwarding rule hours (first five priced together) | | GB processed |
| Cloud CDN | | | cache egress, cache fill, requests |
| Cloud SQL | vCPU and memory hours, storage; HA doubles them; licences for SQL Server (four vCPUs at least); extended support for old versions | backups | |
| Memorystore for Redis | GB-hours of provisioned capacity by tier | | |
| Cloud Storage | | GB-month by class, with minimum durations | Class A and Class B operations, retrieval |
| Cloud Run, Cloud Functions (2nd gen) | minimum instances | | vCPU-seconds, GiB-seconds and requests, with a monthly free grant |
| Pub/Sub | | retained messages | TiB of throughput; first 10 GiB free |
| Cloud Logging | | retention beyond 30 days | GiB ingested beyond 50 GiB per project per month |
| GKE | cluster management fee per hour (one zonal or Autopilot cluster per billing account is covered by a free credit) | | |
| Network | | | internet egress by tier and destination; inter-zone $0.01 per GB charged once, on egress from the source zone; inter-region by distance |

**Sustained use discounts** come by themselves. An N1, N2, N2D, C2, M1 or M2 machine that runs
the whole month costs 20% or 30% less, because each quarter of the month is cheaper than the one
before. E2 and the newer families get none. Stackweight takes the discount off as its own line.
With a [load profile](../definitions.md), the machines a group adds for its busy hours get only
what the time they run earns them.

Committed use discounts (resource- or spend-based) and spot VMs work like reservations and
spot elsewhere. Resource-based rates come from the price list. For a flexible, spend-based
commitment you give the percentage it saves.

Sources: [VM instance pricing](https://cloud.google.com/compute/vm-instance-pricing),
[Disk and image pricing](https://cloud.google.com/compute/disks-image-pricing),
[Network pricing](https://cloud.google.com/vpc/network-pricing),
[Cloud NAT pricing](https://cloud.google.com/nat/pricing),
[Cloud CDN pricing](https://cloud.google.com/cdn/pricing),
[Cloud SQL pricing](https://cloud.google.com/sql/pricing),
[Memorystore for Redis pricing](https://cloud.google.com/memorystore/docs/redis/pricing),
[Cloud Storage pricing](https://cloud.google.com/storage/pricing),
[Cloud Run pricing](https://cloud.google.com/run/pricing),
[Pub/Sub pricing](https://cloud.google.com/pubsub/pricing),
[Cloud Logging pricing](https://cloud.google.com/stackdriver/pricing),
[GKE pricing](https://cloud.google.com/kubernetes-engine/pricing).

## Edge, hosting and database platforms

These platforms mix a plan fee with usage beyond what the plan includes. Stackweight counts
the plan and its included usage once per account, not once per resource.

| Platform | Provisioned | Usage | Worth knowing |
| --- | --- | --- | --- |
| Cloudflare | Zone plans, Workers Paid, load balancing | R2 storage and operations, Workers requests and CPU time, KV, D1, Queues | R2 charges nothing for data out. Workers are billed for CPU time, not for waiting. |
| Vercel | Pro plan | Function CPU, memory and invocations, data transfer, edge requests, blob storage | Prices differ per region. The plan's credit is taken off usage. |
| Netlify | Pro plan | Credits | One credit pool covers bandwidth, compute and requests. |
| Supabase | Pro plan, compute size per project, disk | Data out, storage | Each project runs its own compute; the plan's credit covers one Micro project. |
| Neon | - | Compute hours, storage, data out | Compute can sleep when idle. Without a figure for compute hours the smallest size is priced for the whole month, which is what a busy app needs. |
| MongoDB Atlas | Cluster tier per hour, by region | Data transfer, storage beyond the tier | Transfer within the same cloud region costs less than out to the internet. |
| Upstash | Fixed plans | Commands, storage, data out | Pay as you go suits low rates; a fixed plan suits steady ones. |
| Twingate, Tailscale | Plan per person | People, tagged devices | Billed once for the account, not for each network or connector. Free for a handful of people. The [plan is worked out](../getting-started/private-access.md#what-it-costs). |
| Snowflake, Databricks, Redis Cloud | - | - | No price list is published. Give your own price under `services` in the load definitions. |

A function that waits for an outside service differs most between platforms: AWS Lambda bills
the whole wait, Cloudflare Workers only the CPU time, and Vercel the CPU time plus memory for
as long as the request runs.

## Relations that create charges

A resource can cost money because of what it talks to. These are the relations to look for
in any stack, with the provider that charges them.

| Relation | Charge | AWS | Azure | GCP |
| --- | --- | --- | --- | --- |
| Private subnet to the internet or a regional service through NAT | per GB processed | yes | yes | yes |
| Instance to a NAT gateway in another zone | cross-zone per GB | yes | not charged at the time of writing | yes |
| App servers to a database or cache in another zone | cross-zone per GB | yes, both directions | not charged at the time of writing | yes, source side |
| Database primary to its synchronous standby | free | free | free | free |
| Anything to the internet | egress per GB, in tiers | yes | yes | yes |
| Origin to the CDN | origin to edge transfer | free from AWS origins | see the Front Door page | cache fill per GB |
| Viewer uploads through the CDN to the origin | per GB to the origin | yes | see the Front Door page | see the Cloud CDN page |
| Load balancer traffic | capacity units or GB processed | LCUs | GB processed / capacity units | GB processed |
| Internet-facing load balancer | public IPv4 per zone node | yes | one static IP | one forwarding rule |
| A database or service on another platform | egress on one side, sometimes a transfer price on the other | regional transfer when it runs in the same region, else egress | egress | egress |
| Logs from every request | GB ingested, then stored | yes | yes | beyond 50 GiB |
| Encryption with a customer managed key | per request | yes | yes | yes |
| Backups and snapshots | beyond the allowance | beyond 100% of DB storage | beyond 100% | per GB |

Taxes are out of scope. Bills for accounts in India, for example, add 18% GST on top of the
list prices; other countries add VAT or sales tax.
