# Accuracy

How close the estimates come to what a system really does, how that was measured, and where they
are off.

## Cost

The cost engine is checked against the providers' own arithmetic. Every worked example that a
pricing page prints, and that a stack can describe, was turned into a stack with its usage and
priced with the provider's published prices. The estimate has to land within 1% of the page. When
one did not, the engine or a cost model was fixed, not the example.

| Checked against | Number | Result |
| --- | ---: | --- |
| Worked examples and price tables on the providers' pages | 124 | All within 1%. 113 agree to half a cent or to 0.01% |
| Whole stacks with a month of changing load, worked out by hand line by line | 10 | Every line within half a cent |
| The realistic shop stack in `ap-south-1`, checked by hand | 1 | 0.3% above the hand calculation ([why](pricing-gaps.md#worked-check-the-realistic-shop-stack)) |

The cases are in `packages/core/tests/realism/`. Each one names its page and the day it was read
(24 or 25 December 2026). They run with every build:

```sh
uv run pytest packages/core/tests/realism
```

```text
314 passed in 6.35s
```

### AWS

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Lambda](https://aws.amazon.com/lambda/pricing/) | 3 | none |
| [Elastic Load Balancing](https://aws.amazon.com/elasticloadbalancing/pricing/) | 7 | 0.09% |
| [DynamoDB on demand](https://aws.amazon.com/dynamodb/pricing/on-demand/) | 3 | none |
| [DynamoDB provisioned](https://aws.amazon.com/dynamodb/pricing/provisioned/) | 2 | 0.50% |
| [API Gateway](https://aws.amazon.com/api-gateway/pricing/) | 6 | none |
| [Fargate](https://aws.amazon.com/fargate/pricing/) | 3 | none |
| [Step Functions](https://aws.amazon.com/step-functions/pricing/) | 4 | 0.02% |
| [Secrets Manager](https://aws.amazon.com/secrets-manager/pricing/) | 1 | none |
| [EBS](https://aws.amazon.com/ebs/pricing/) | 7 | 0.39% |
| [Kinesis Data Streams](https://aws.amazon.com/kinesis/data-streams/pricing/) | 2 | none |
| [KMS](https://aws.amazon.com/kms/pricing/) | 3 | none |
| [Route 53](https://aws.amazon.com/route53/pricing/) | 3 | none |
| [VPC: public IPv4 and NAT gateway](https://aws.amazon.com/vpc/pricing/) | 2 | none |
| [Glue](https://aws.amazon.com/glue/pricing/) | 2 | none |
| [EKS](https://aws.amazon.com/eks/pricing/) | 2 | none |
| [CloudWatch](https://aws.amazon.com/cloudwatch/pricing/) | 1 | none |
| [ElastiCache](https://aws.amazon.com/elasticache/pricing/) | 7 | 0.10% |
| [IAM Access Analyzer](https://aws.amazon.com/iam/access-analyzer/pricing/) | 2 | none |
| [MSK](https://aws.amazon.com/msk/pricing/) | 4 | 0.01% |
| [Dedicated Hosts](https://aws.amazon.com/ec2/dedicated-hosts/pricing/) | 1 | none, by hand |
| [Cloud WAN](https://aws.amazon.com/cloud-wan/pricing/) | 1 | none, by hand |

### Azure

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Application Gateway](https://learn.microsoft.com/en-us/azure/application-gateway/understanding-pricing) | 6 | none |
| [Functions](https://azure.microsoft.com/en-us/pricing/details/functions/) | 1 | none |
| [Blob storage](https://learn.microsoft.com/en-us/azure/storage/blobs/blob-storage-estimate-costs) | 3 | none |
| [Cosmos DB](https://learn.microsoft.com/en-us/azure/cosmos-db/understand-your-bill) | 10 | none |
| [SQL Database serverless](https://learn.microsoft.com/en-us/azure/azure-sql/database/serverless-tier-billing) | 1 | none |
| [Front Door](https://learn.microsoft.com/en-us/azure/frontdoor/understanding-pricing) | 2 | 0.88% |
| [Managed disks](https://learn.microsoft.com/en-us/azure/virtual-machines/disks-understand-billing) | 5 | 0.02% |

### Google Cloud

| Page | Examples | Largest difference |
| --- | ---: | ---: |
| [Cloud NAT](https://cloud.google.com/nat/pricing) | 2 | none |
| [Cloud Load Balancing](https://cloud.google.com/load-balancing/pricing) | 4 | none |
| [Cloud KMS](https://cloud.google.com/kms/pricing) | 1 | none |
| [Cloud DNS](https://cloud.google.com/dns/pricing) | 2 | none |
| [Cloud Run](https://cloud.google.com/run/pricing) | 1 | none |
| [Filestore](https://cloud.google.com/filestore/pricing) | 1 | none |
| [Spanner](https://cloud.google.com/spanner/pricing) | 1 | none |
| [Compute Engine machines](https://cloud.google.com/compute/vm-instance-pricing) | 11 | none |
| [Sustained use discount](https://cloud.google.com/compute/docs/sustained-use-discounts) | 1 | none |
| [Cloud SQL](https://cloud.google.com/sql/pricing) | 4 | none |
| [Bigtable](https://cloud.google.com/bigtable/pricing) | 1 | none |
| [Memorystore for Redis](https://cloud.google.com/memorystore/docs/redis/pricing) | 1 | none |

### Where the differences come from

- **Front Door, 0.88%.** The page works with 0.084 dollars per GB for the first 10 TB. The price
  list has 0.0825. The estimate follows the price list.
- **DynamoDB provisioned, 0.50%, and EBS io2, 0.39%.** The pages round in the middle of the
  calculation. The estimate rounds nothing until the end.
- **Everything else** is the last cent of a page that prints whole cents.

Some pages contradict themselves. The case then follows the page's own lines:

- The Cosmos DB page prints 6,010 dollars for an account that writes in every region. Its lines add
  up to 4,858.
- The Front Door page prints 1,727 dollars. Its lines add up to 1,707.
- The Fargate page's Windows example uses older rates than the price list. The case uses the page's
  rates, so it checks the calculation and not the price.

### Whole stacks

Each stack mixes provisioned, stored and usage charges, with a load that changes over the month.
The bill was worked out by hand from the published prices.

| Stack | A month | Lines |
| --- | ---: | ---: |
| AWS shop: two servers, a load balancer, a standby database, a NAT gateway and an evening peak | $1,614.01 | 14 |
| AWS serverless API that nobody calls | $0.00 | 0 |
| The same API in its first month, 100,000 requests on weekdays | $3.33 | 9 |
| The same API after growth, 500 million requests | $1,750.07 | 9 |
| AWS container platform: a cluster, storage past 50 TB and shared files | $2,657.68 | 10 |
| Azure business app used on weekdays | $387.16 | 9 |
| Azure event service: quiet days and one campaign week | $290.77 | 8 |
| Google Cloud web app: two N1 machines, a load balancer and a database | $362.00 | 16 |
| Google Cloud pipeline that is busy at night | $144.40 | 10 |
| A base on AWS with a stage on Azure | $168.58 | 8 |

### What always has to hold

Property tests take every case above and check that:

- more usage never costs less;
- two resources that share the work cost the same per unit as one, because tiers and free
  allowances belong to the account;
- the total is the sum of its lines, with no rounding on the way, in any display currency;
- only what is billed by the hour follows the hours of the month;
- a credit pays for what is left after discounts, and never more.

There is one exception to the first rule, and it is Google's own. Up to 32 machines, Cloud NAT
costs 0.0014 dollars an hour for each; above 32 it is a flat 0.044. The 33rd machine makes the
gateway slightly cheaper.

### What the checks do not cover

- **AWS** prices come from AWS's own price list, for `us-east-1` in most cases. Other regions use
  the same rules with their own rows.
- **Azure** meters were compared with the 22 services in the project's price snapshot (virtual
  machines, disks, databases, networks, Front Door, storage, functions and others). For the other Azure services the
  meter names follow the pricing pages and have not been compared with the price list. When a name
  is wrong the resource shows as not priced, never with a wrong price.
- **Google Cloud** needs an API key for its price list. The tests use the names of the price list
  with the prices of the pages, for `us-central1`. The vCPU and memory prices of the machine types
  were derived from the machine prices on the page, so those 11 cases check how a machine is put
  together, not an independent price.
- A page's example shows the charges of one service. What a real bill adds is taxes, support plans,
  private terms, and work nobody described. See [Pricing gaps](pricing-gaps.md).

To compare with a bill of your own, set the [hours of the month](../getting-started/estimate.md#hours-in-the-month),
the discounts and the credits, and give the usage figures of that month.
