# Fixture price rows

`aws_dating_app.rows.jsonl` holds made-up AWS prices for the `aws_dating_app` test stack.
They are not real provider prices and must never be used for a real estimate. Every SKU
starts with `FIXTURE-`.

Each line is one price row in the snapshot row format. Turn the file into a snapshot with:

```sh
stackweight prices import aws_dating_app.rows.jsonl --out aws-fixture.jsonl.gz \
  --source "fixture: made-up prices for tests"
```

The golden estimate test builds the snapshot with a fixed creation time, so its snapshot id
stays the same from run to run.

`aws_test_stack.rows.jsonl` holds made-up ap-south-1 prices for the `aws_test_stack` pair (the
same infrastructure written in Terraform and in Ansible) and for the `aws_web_alb` Ansible
stack. The Terraform/Ansible parity test prices both versions of the test stack with it and
expects the same estimate.

`azure_stacks.rows.jsonl` holds made-up Azure prices for the `azure_*` stacks, each written in
Terraform and in Bicep and some in ARM JSON too. Prices differ by region, so an estimate that
reads the wrong region shows. The names of the products, meters, units and price regions are
Azure's own, so the lookups are the ones a real snapshot answers. The Azure parity test expects the same estimate from every
version of a stack.

`aws_live_rows.jsonl` holds real AWS on-demand rows copied from the live ap-south-1 and
us-east-1 offer files on 2026-12-23, trimmed to the attributes the catalog filters read. For
each lookup it keeps the standard row and the look-alike rows that once matched instead
(ElastiCache extended support, regional NAT gateway, S3 annotation requests, RDS rows of other
engines). `test_live_aws_rows.py` checks that every lookup selects exactly one of them.

`aws_transfer_rows.jsonl`, `aws_data_lake.rows.jsonl` and `aws_outside_app.rows.jsonl` hold
real AWS on-demand rows too, from the live ap-south-1 offer files of 2026-12-23 and 2026-12-24:
data transfer, the data lake services with their look-alike rows, and the rows the
`outside_app` stack uses. The tests that read them check each amount by hand.

`aws_kubernetes.rows.jsonl` holds real on-demand rows from the ap-south-1 offer files of
2026-12-25: EKS clusters, Fargate pods and Auto Mode fees, the machines, disks, load balancers, NAT gateway and
database the `kubernetes/shop` stack uses. `test_kubernetes.py` checks the amounts by hand.

`azure_kubernetes.rows.jsonl` holds real eastus rows of the Azure Retail Prices API from
2026-12-25. `gcp_kubernetes.rows.jsonl` holds the names and ids of real us-central1 SKUs with the
prices of Google Cloud's pricing pages (retrieved 2026-10-26): E2 machines, persistent disks,
GKE clusters, Autopilot pods and forwarding rules. `test_kubernetes_clouds.py` reads both.

`photo_shop_aws.rows.jsonl` and `photo_shop_azure.rows.jsonl` hold made-up prices for the
`systems/photo_shop` example: one system of four deployments on two clouds, used by the guides
on deployments, comparing and the request flow.

`aws_burst.rows.jsonl` holds real on-demand rows from the ap-south-1 offer files of 2026-12-24: what a vCPU
hour above the baseline costs on burstable machines and databases of every engine, and the hours of a few of
them.
