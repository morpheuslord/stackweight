# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html), written as PEP 440 versions
for Python packaging. The first development release is 1.0.0.dev1.

## [Unreleased]

## [1.0.0.dev6] - 2026-12-23

### Added

- Price library in Admin > Prices. Pulls: each provider's active snapshot (rows, when and
  from which official source it was pulled, snapshot id, services, estimated disk use,
  `PRICING_REGIONS` limit), a pull in progress, the last failed pull with its reason in plain
  words, a Pull now button per provider (audited, disabled while a pull runs), the next
  scheduled pull from `PRICING_REFRESH_CRON` in UTC and the viewer's time, and every kept
  snapshot. Coverage: rows per service and per region of the active snapshot, with the
  regions `PRICING_REGIONS` names that came back empty. Search: price rows by provider and
  service, region or SKU, narrowed by attribute text and term, 50 a page, stopped after five
  seconds. New endpoints `GET /pricing/library`, `/pricing/coverage` and `/pricing/search`
  for instance administrators, and `GET /pricing/rows/{provider}/{sku}` for every signed-in
  user.
- Price used: each priced cost line in the Inspector shows the price row it was priced with
  (SKU, price per unit, snapshot, pull date); superadmins can open the row on the Prices
  page.
- A hash index on the price SKU (migration 0008), so one row is found without reading a whole
  snapshot, and per-service-and-region row counts recorded with each new snapshot.

- Always-free allowances. Each provider's catalog has a `free_allowances.yaml` with what
  every account gets free each month (for AWS: CloudFront 1 TB and 10 million requests, 100
  GB of internet egress, SQS and SNS 1 million requests, CloudWatch Logs 5 GB, Lambda 1
  million requests and 400,000 GB-seconds, KMS 20,000 requests, DynamoDB 25 GB and 25 read
  and write units; Azure and Google Cloud equivalents), with scope, source page and the day
  it was read. An account-level step after pricing takes each off once and shows it as its
  own negative line, such as "AWS free allowance: CloudFront 1 TB data out". A free first
  tier already in a price list is replaced by the allowance, so it counts once per account.
  The project setting "Apply free allowances" (on by default; `apply_free_allowances` in
  project settings, `free_allowances` in pricing adjustments) turns it off. The Inspector's
  cost summary lists the allowances taken off, and the AI explanation is told about them.

- Two reference pages on pricing: how AWS, Azure and Google Cloud build their prices
  (provisioned, accumulated and usage charges, billing granularity, free allowances, and the
  relations between resources that create charges, with links to each provider's pricing
  pages), and a list of known gaps in the estimate with their size and a proposed fix. The
  gaps page includes a line-by-line check of the realistic shop stack against AWS's published
  ap-south-1 prices: Stackweight's $2,633.81 is within 0.1% of the hand check, with CloudFront
  origin transfer missing and the always-free allowances not applied as the two largest
  differences.

### Changed

- Volume tiers are run on the account's total use of a price instead of per line item: line
  items on the same price (provider, region, SKU and unit) are summed, tiered once and the
  cost shared back by quantity, marked with `tier_pool`. The cost range settles these pools
  and the free allowances again at its scaled quantities. Golden estimates change: the
  dating-app stack is $25.65 lower ($363.75 to $338.10: CloudFront 200 GB and 5 million
  requests, 5 GB of logs ingested and 5 GB stored), and the realistic shop stack against
  live ap-south-1 prices is $127.81 lower ($2,633.81 to $2,506.00).
- Database, cache and queue calls carry bytes: a relation may give `bytes_each` on any
  counted operation, and `db_read` (2 KiB), `db_write`, `cache_read`, `cache_write` and
  `queue_message` (1 KiB each) have assumed defaults, so cross-zone transfer between app
  servers and a database or cache in another zone, and NAT processing of calls to managed
  services, are priced. Line items priced from an assumed size read it as an assumed input.
- CloudFront prices the data it sends to the origin (uploads and request bodies, POST and
  PUT), mapped from the bytes viewers send through a distribution: $0.160 per GB from India,
  $0.020 from the United States and Europe. Azure Front Door prices its edge-to-origin
  transfer the same way. The shop stack's 720 GB of uploads add $115.21 a month.
- Where the users are: definitions (`viewers`) and scenarios (`load_inputs.viewers`) can give
  the share of viewers per edge geography (`united_states`, `europe`, `india`, `japan` and
  so on). CloudFront prices data out, requests and data sent to the origin per geography,
  each on its own line; without the setting every viewer is near the stack's region, as
  before. Snapshots now hold every geography's CloudFront edge prices in each region, so
  download prices again to price viewers outside the region's own geography.
- Stored data grows: data that `bytes_stored` operations keep (S3, DynamoDB, Aurora, EFS,
  Azure Storage, Cloud Storage) grows every month, and a new month setting (scenario
  `load_inputs.month`, `stackweight evaluate --month`, a project default on the server; month
  1 by default) prices stored data as the starting `stored_bytes` figure plus that many months
  of growth. The shop's bucket holds 1,457 GB in month 1 instead of 900 GB.
- Archived CloudWatch logs are derived when no `log_stored_bytes` is given: what the group
  ingests each month, kept for its `retention_in_days` (for ever when 0) up to the priced
  month, compressed to an assumed 15%.
- RDS and Aurora backup storage is derived when no `backup_stored_bytes` is given: a full
  copy plus the changed data written each day, kept for `backup_retention_period` days, less
  AWS's free allowance of the database storage provisioned in the region, shared among the
  region's databases. Figures that rest on an assumption mark their line items as assumed.
- Serverless compute time follows the load: a Lambda function, an Azure function or a
  Cloud Run function with no `avg_duration_ms` gets its invocations' `latency_ms` (rounded up
  to whole milliseconds, as billed), or the `function_ms` routed to it; a Cloud Run service
  with no `instance_seconds_per_month` bills its requests' time shared by the requests an
  instance serves at once (assumed a quarter of `max_instance_request_concurrency`).
- Load balancer capacity units are billed hour by hour: each hour of the time profile takes
  its largest dimension, figures from the load follow the hour and figures given by hand stay
  fixed, and the hours are summed. With no `new_connections_per_s`, the load balancer's
  requests open one new connection per ten requests (assumed).
- Alternatives next to the estimate, not in its totals: the cheapest CloudFront flat-rate
  plan (Free, Pro $15, Business $200, Premium $1,000 a month; figures in the catalog's
  `plans.yaml`) whose request and data limits the usage fits, when it costs less than the
  pay-as-you-go lines it replaces, and an S3 gateway endpoint where S3 traffic pays NAT
  processing. The shop stack could save $334.34 with the Premium plan and $60.92 with an
  endpoint. `stackweight estimate` and `evaluate` list them under the total.
- Small charges implied by configuration: the Secrets Manager secret that
  `manage_master_user_password` creates for an RDS instance or Aurora cluster ($0.40 a
  month), CloudWatch metric alarms (standard and high resolution) and composite alarms, and
  log groups in the Infrequent Access class ingesting at their own, lower rate.
- DynamoDB request units are counted from the item size and a relation's new `consistency`
  (`eventual` by default, `strong` or `transactional`): half a unit per 4 KB for an
  eventually consistent read, one for a strong read, one per 1 KB for a write, twice that in a
  transaction, instead of one unit per call.

- Project settings take the month to price and where the users are (shares per place); the
  web settings page has fields for both, and the Inspector's cost summary says which month is
  priced, where the users are, and which cheaper ways to pay the estimate found.
- The pricing gaps page marks gaps 2, 4 to 11 and 13 as fixed and checks the shop stack
  again: $2,772.03 a month for month 1, against $2,633.81 before.

- When AWS or Google Cloud picks the zone of a resource (a database or cache in a multi-zone
  subnet group, a read replica with no zone), cross-zone transfer charges the expected share
  that crosses zones, marked as assumed, instead of showing the line as unpriced.

### Fixed

- The release built the arm64 images under QEMU emulation, and `pnpm install` crashed there
  with "Illegal instruction". Each platform now builds on its own native runner, and the
  image check on main builds arm64 too.

- Traffic from an instance to a regional service through a NAT gateway in another zone (S3
  uploads, CloudWatch Logs) now pays the cross-zone leg to the gateway. The shop stack missed
  $11.47 a month.

- Load and price calculations were slow once every AWS region was downloaded (8.7 million
  price rows). Each price query read every EC2 row of its region, about 270,000 rows and
  490 MB, because the GIN index on price attributes could not narrow queries that name
  common values (`Linux`, `Shared`) and the planner had no statistics for a new download;
  the same machine size was also looked up again at every sweep point. Two expression
  indexes on `instanceType` and `productFamily` replace the GIN index (migration 0007,
  built concurrently), exact attribute filters are written so they can use them, machine
  sizes are cached, and a price download or import now analyses the table when it
  finishes. The realistic stack against the full AWS table: 6.0 s to 0.14 s without the
  sweep, 16 s to 0.15 s with it. Imports are about three times faster and the table is
  about 1.8 GB smaller.
- An evaluation could hang on "Evaluating the scenario" for good, and every later one fail
  until the server restarted, once every AWS and Azure region was loaded. A price query
  that reached a whole region's EC2 rows loaded them all at once (about 2.7 GB in one
  evaluation process, measured with 270,000 rows), so the kernel killed the process for
  lack of memory and the process pool stopped working. Price rows are now streamed in
  chunks and checked one at a time (43 MB for the same query), and the price cache is
  bounded by price points as well as entries. A pool broken by a killed process is
  replaced once and the evaluation retried; if it fails again the API answers 503 "The
  calculation stopped unexpectedly", the progress stream reports `failed`, the workspace
  shows the error with a Try again button instead of spinning, and the log names how the
  process ended (such as `killed by SIGKILL`). `/readyz` reports a restarted pool, and the
  Komodo compose file runs 2 evaluation processes (`EVAL_WORKERS`) instead of one per CPU.

## [1.0.0.dev5] - 2026-12-23

### Added

- A realistic test set: one web shop on AWS (ap-south-1) written in Terraform and in Ansible
  (`aws_realistic`): CloudFront in front of an application load balancer and the uploads
  bucket, API servers and queue workers in two zones, Redis, a Multi-AZ PostgreSQL primary
  with a read replica, SQS with a dead-letter queue, NAT egress, route tables and log groups,
  with a load definition that follows the whole traffic route and fits both versions. The
  parity test now covers both test pairs and also requires the same utilisation, first
  bottleneck, load flow and priced usage for the realistic pair. New docs page: A realistic
  example.
- Load definitions: `actions` on a relation limits it to those actions' units, so one
  operation can take different routes for different actions; `runs_on` starts an action's
  operations on the resources it runs on (queue consumers, scheduled jobs); `miss_to` can be
  a hop with its own `split` and `then`; `via` takes any target; selectors take `derived`
  (`standby`, `node`) for derived nodes; a definition-level `time_profile` is used when the
  scenario has none; and a `usage` section gives figures the load cannot measure (bytes
  stored, backups, a load balancer's connections), which replace the load's own.
- Capacities: EC2 CPU time from the published vCPU count (`aws.ec2.vcpu_time`) and RDS
  connections from the default `max_connections` of PostgreSQL and MySQL. RDS and
  ElastiCache classes now give `spec` sizes too (which also lets RDS extended support price).
- Catalog: CloudFront counts API requests that pass through it as requests; log bytes a
  definition sends to a CloudWatch log group are priced as ingestion there; hidden-cost rules
  take an `unless` condition, checked before `when`.
- Ansible: `community.aws.sqs_queue` and `community.aws.elasticache_subnet_group`; read
  replicas (`source_db_instance_identifier`) and tags on `rds_instance`, log groups and NAT
  gateways; a cache's `cache_subnet_group` links to its subnet group.

### Changed

- Selectors in load definitions no longer match derived nodes (a Multi-AZ standby, load
  balancer zone nodes); name them by address or with `derived`.
- A unit of work that starts at a resource a relation targets stays on it: the API servers'
  `cpu_ms` no longer shows as a hop from the internet in the load flow, and a worker's CPU
  time no longer moves to another worker.
- Cross-zone transfer is not charged, and no longer reported as unpriced, for flows to or
  from regional services (S3, CloudFront, CloudWatch Logs, SQS, SNS, DynamoDB, Lambda) and
  load balancers.
- Read replicas get no backup storage line unless they keep backups, and ElastiCache
  clusters and replication groups none unless `snapshot_retention_limit` is above 0.

### Fixed

- The Definitions form shows selector targets and routes in plain words ("every aws_lb, then
  aws_instance with role=api (split evenly)", "3% miss and go to every aws_s3_bucket",
  "copied to the standby of ...") instead of an empty target and raw JSON, and a rate with no
  base driver reads "every second" instead of "per ?".


- An Ansible task's registered result points at the resource the module manages, not at
  the children made from its arguments: a CloudFront origin that reads a load balancer's
  `dns_name` links to the load balancer, not to its listeners. Listeners made from a load
  balancer's `listeners` no longer take its zones and subnets, matching Terraform.
- The Terraform and Ansible parity test passed its usage figures as `Decimal`, which the
  cost expressions refused, so the "with usage" case compared two unpriced estimates.

## [1.0.0.dev4] - 2026-12-23

### Added

- Scan management. Each scan has a number in its project that is never reused
  (`Scan #14`), an optional display name and, when it was made by editing another scan's
  files, a link to that scan (`number`, `name`, `display_name` and `parent_scan_id` on every
  scan; migration 0005). `PATCH /scans/{id}` renames a scan (`scan.update`, held by editors
  and maintainers). `DELETE /scans/{id}` can now also be used by the user who uploaded the
  scan while they hold `scan.create`, and records the scan's number and name in the audit
  log. `GET /scans/{id}/files` and `GET /scans/{id}/files/content` read an uploaded scan's
  source files from its kept archive through the safe extractor, and
  `POST /scans/{id}/revisions` saves edited, added and deleted files as a new scan linked to
  the original, parsed and evaluated through the normal upload pipeline (same size limit,
  path checks and parser sandbox; `scan.create`; audited as `scan.revised`). Agent scans
  have no files on the server and say so.
- The web app's Scans table and the scan workspace header have a menu with Rename, Edit
  files and Delete (with confirmation). Edit files opens a file tree and the Monaco editor
  with HCL, YAML and INI highlighting; Save as new scan makes the revision, and Compare shows
  a revision beside the scan it was edited from. Mock mode serves the same.
- `stackweight agent scans list`, `rename` and `delete`, and an agent key scope
  `scans.manage` (rename and delete the project's scans), offered as "Manage scans" when a
  key is created.

- The inspector sums up the whole stack in plain sentences for the diagram's active view
  when nothing is selected, and behind a "Selected resource" / "Whole stack" switch when
  something is. Load: requests entering at peak, where each driver's traffic comes in, the
  busiest resources and how close each is to capacity, and what has no capacity figure.
  Cost: total and range, biggest costs, costs that are easy to miss, and what is unpriced
  and why (from the API's unpriced notes). Bottlenecks: what runs out first and at what load,
  what would help (the bigger-class suggestion where there is one) and what comes next.
  Division: cost and traffic by region, network, subnet, kind of service and driver.
  Resources named in the text select that resource; the raw figures sit behind an expander.
- A selected resource opens with a few plain sentences (what and where it is, load at peak,
  bottleneck rank, monthly cost), and its Attributes tab names settings in words ("Multi
  AZ: Yes") with the code's names under "The raw values".
- Ansible: `community.aws.elb_target` (one target registration, as
  `aws_lb_target_group_attachment`) and `community.aws.elasticache` (as
  `aws_elasticache_cluster`, with the module's defaults) are mapped. A new page, "Parse an
  Ansible stack", lists every covered module and how links between tasks are inferred.
- The test stacks `aws_test_stack` (Terraform and Ansible, the same infrastructure) are test
  fixtures, with made-up ap-south-1 prices. A parity test requires both to give the same
  resources, links, placement, priced attributes and estimate (370.63 USD per month with
  the fixture prices), with and without usage figures.
- Optional AI explanations of computed results, off by default. A superadmin picks
  OpenRouter, Anthropic, OpenAI or Ollama in Admin settings (new AI tab: provider, model
  from the provider's list, API key or Ollama base URL, on/off, Send test prompt), and each
  organisation turns them on in its settings (`ai_explanations`). The scan workspace's
  Inspector then has Explain buttons for the Load, Cost, Bottlenecks and Division views and
  the selected resource, an "Ask about this scan" box, and a "What gets sent" preview shown
  before the first call. Only computed results are sent (addresses, types, regions, size
  classes, links, costs, utilisation, bottlenecks, division, unpriced reasons), never file
  contents, other attribute values, secrets or emails. New endpoints: `GET`/`PUT
  /admin/ai`, `POST /admin/ai/models`, `POST /admin/ai/test`, `GET /scans/{id}/ai-status`,
  `POST /scans/{id}/explain/preview` and `POST /scans/{id}/explain`. Keys are sealed with
  `SECRET_KEY_ENCRYPTION` and only their last four characters are shown; calls are time
  limited, token capped and rate limited per person; logs keep only provider, model, token
  counts and duration; setting changes and tests are audited. New optional settings
  `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY` (or `_FILE`), `AI_BASE_URL`,
  `AI_TIMEOUT_SECONDS`, `AI_MAX_OUTPUT_TOKENS` and `AI_REQUESTS_PER_HOUR` seed the default;
  the Komodo and Docker Compose files and the docs (Deploy, AI explanations; Explain results
  with AI) cover them, including which hosts the API container must reach.

- Every unpriced part of an estimate says why in a plain sentence. Evaluation responses
  (`POST /scenarios/{id}/evaluate`, `POST /scans/{id}/evaluate`, `GET /evaluations/{id}` and
  the JSON export) carry `unpriced`: one note per unpriced line item, and per unpriced
  resource without items, with a `code` (`prices_not_downloaded`, `price_download_running`,
  `region_not_downloaded`, `no_price_in_region`, `usage_not_set` with the `usage_keys` to
  set, `value_unknown`, `region_unknown`, `not_in_catalog`, `provider_needs_key`,
  `cannot_compute`) and a `message`. The CSV export has a `why_unpriced` column. The
  inspector's cost lines show the sentence, the Coverage page lists the reasons ("Why some
  items have no price"), the overview's "not priced" note links there, and the overview says
  when a provider's first price download is still running. The admin pricing page shows a
  first download as running instead of failed.

### Changed

- `stackweight agent scan` prints the scan's page in the web app (from the new `web_url` of
  the submit answer) instead of its API address, which the agent key cannot open. The scan
  list numbers scans as the server does, so numbers no longer shift when a scan is deleted.
- The scan files page, like the definitions page, lets Monaco add `<style>` elements
  (`style-src-elem 'unsafe-inline'`) on that one route; every other page keeps the
  nonce-only policy.
- The load sweep's first five points (both ends, the middle and the quarters) are published
  on the evaluation's progress stream as soon as they are computed, and the Load sweep,
  Heatmap and Overview charts draw them while the rest fill in. Sweep points carry
  `unpriced`, and `total_usd` is `null` when nothing that costs money is priced.
- The result of an unsaved evaluation (a workspace edit, or the load sweep the charts ask
  for) is kept in Redis, compressed, by its input hash for `EVALUATION_CACHE_MINUTES` (60 by
  default; 0 keeps nothing). Reopening the charts, or undoing an edit, answers at once with
  `cached: true` instead of computing again. The hash covers the active price snapshots,
  definitions and benchmarks, so a kept result is never out of date.
- The load sweep is about five times faster: it routes each action once and adds the
  actions up at each point's rates (routing is linear in the rates), and prices again only
  the resources and hidden-cost items whose usage changed between points. A 20-point sweep
  of the 500-resource test stack went from about 2.9 s to about 0.55 s; the results are the
  same as routing and pricing every point from scratch. Points are computed coarse first
  (both ends, the middle, then the points between).
- The Komodo stack passes `GCP_PRICING_API_KEY` through (optional, empty by default) and
  keeps one price download per provider (`PRICING_KEEP_SNAPSHOTS`, 1 unless set): an
  all-region AWS download is about 17 GB in PostgreSQL. Its `.env.example` leaves
  `PRICING_REGIONS` commented out (every region, the default) as an optional narrowing, and
  the homelab `.env.example` takes `GCP_PRICING_API_KEY` as an alternative to the secret
  file. The Komodo and homelab guides have a Prices section with measured download times and
  disk use, and the steps to create a free Cloud Billing API key for GCP.
- The Load lens shows a resource's share of the stack's traffic (`15% · 1,500/s`) where it
  has no capacity figure, instead of only "no cap.", and "no traffic" where the load
  definition sends it none, so the distribution of load is visible on every resource.

### Fixed

- AWS lookups now pick the standard price row from the live price lists. ElastiCache node
  hours took the paid extended support row ($0.017 instead of $0.021 for cache.t3.micro in
  ap-south-1); NAT gateway hours and processing took a regional NAT gateway row; RDS backup
  storage took a SQL Server row (it now reads the engine's own row, or the Any row); S3 PUT
  and GET requests took the annotation request rows. Each lookup now matches one SKU, checked
  against real ap-south-1 and us-east-1 rows, and when a filter still matches a variant
  (extended support, regional NAT gateway, annotation) the standard row wins.
- MSK broker hours and storage, and CloudFront data out and HTTPS requests, matched no live
  row. Broker rows name the broker as `Kafka.m5.large`, so the new `_isuffix` filter matches
  the usage type ignoring case. CloudFront's edge prices sit in its `aws-other` offer file; the
  fetcher now copies each edge geography's rows into the regions it serves (ap-south-1 gets
  India, us-east-1 the United States), and HTTPS requests read the Tier2 GET/HEAD row instead
  of the proxy request row. Refetch AWS prices to pick up the CloudFront rows.
- `stackweight agent scan` printed `evaluating: https://<host>/api/v1/scans/<id>`, an
  address that answers 403 `agent_key_scope_missing` for the same key.
- The reprice job's query used `Select.distinct()` with columns, deprecated in SQLAlchemy
  2.1; it uses `DISTINCT ON` through `postgresql.distinct_on` with the same result.
- The Network and Flow diagrams keep every resource and edge drawn when the estimate updates
  (moving a driver slider, typing a value): before, each update left only the empty frames
  until the view was switched. An update no longer lays the diagram out again, so the zoom,
  the scroll position and the selection stay where they were.
- Ansible: a listener's `TargetGroupName` in `DefaultActions` now links the listener to the
  target group, as Terraform's `default_action` does. A name that no task creates (a target
  group, subnet group or security group the playbook never makes) is reported with the
  warning `ansible_reference_not_found` instead of being dropped without a word.
- Ansible: a load balancer and a database subnet group record every subnet they are placed
  in, and their zones and network, as Terraform does, so an internet-facing ALB's zone-node
  public addresses are priced (they were "not set") and the diagram groups it by zone.
- Ansible: `amazon.aws.ec2_instance`'s `name` is the instance's `Name` tag, so tag
  selectors in load definitions match Ansible instances as they match Terraform ones.

- Charts (reported on 1.0.0.dev3): "Capacity used per dimension at peak" drew a vertical
  line with one dot when only two dimensions had a capacity figure. It now shows every
  resource and dimension with a figure, as a radar only with three dimensions or more and a
  few resources, otherwise as bars in the band's colour and pattern with the percentage
  printed, and a sentence names the resources with no capacity figure. The Bottlenecks tab
  uses the same chart.
- The division sankey drew driver and action labels over each other ("place_order" on
  "upload_image") and cut off rates on the right ("primary#standby"). Labels are one line,
  nodes keep a label line apart, the chart grows taller for a long column, long names are
  cut with an ellipsis (whole in the tooltip), and the right margin fits the longest label.
- The other chart tabs handle thin data: the sweep draws the eight busiest lines and gaps
  where cost was not computed (never $0), scales its axis to the data and reads multiples of
  today's load; the heatmap draws the twelve busiest rows with band patterns and readable
  cell labels; the sunburst has room for its labels; the waterfall names the ten largest
  changes and sums the rest; each says in a sentence why it has nothing to draw.
- The scan list showed "$0" for a scan whose estimate had nothing priced. Each scan's
  `summary` in `GET /projects/{id}/scans` carries `unpriced`, and the list shows "Unknown"
  or "Partial: N items not priced" as the overview does, with no change arrow against an
  unknown total. Comparisons carry `base_unpriced` and `other_unpriced`, and the comparison
  chart and table read the same way.
- The project overview and scan list showed "Unknown" (and the scan list "$0") for a scan
  uploaded before the first price download finished, while its workspace showed a price: a
  baseline was evaluated once, at ingest, and never again. Now, when a provider's prices
  become active (a refresh or an import), the new `reprice_baselines` job evaluates again
  every done scan's baseline that read another snapshot of that provider, or none. The
  scheduler queues it at start-up too, so existing installations catch up after the upgrade,
  and it refreshes a provider whose last download lacks a price list the catalog now reads.
  Evaluations record the snapshot of each provider they read (`evaluations.snapshot_ids`,
  migration 0004); the job keeps the three newest evaluations of each baseline it requeues.
- AWS EC2 instances and EBS volumes (instance roots included) came out unpriced with live
  prices: the live CSV offer files title the columns `CapacityStatus` and `Volume API Name`,
  which were read as `capacityStatus` and `volumeAPIName` while the catalog filters on
  `capacitystatus` and `volumeApiName`. Both are mapped now. AWS prices downloaded before
  this release need a new download; the scheduler starts one by itself after the upgrade,
  because the catalog now also reads the `AWSDataTransfer` list.
- AWS cross-zone transfer and internet egress read the `AWSDataTransfer` price list, where
  AWS publishes them, instead of `AmazonEC2`, which has no data transfer rows; the
  account-wide free allowance rows are left out.
- An internet-facing load balancer's public IPv4 addresses and an interface VPC endpoint's
  hours count the subnets the stack references even when their ids are known only after
  apply (`subnet_count`, which cost models and hidden rules can read).
- Progress for long calculations, with the step, counts and time left ("Load sweep: point 7
  of 20, about 12 s left"). The core evaluator takes an optional progress callback that
  reports each step (scenario, load routing, saturation checks, pricing resources, sweep
  points) with the fraction done; `stackweight.progress` words it and estimates the time
  left, smoothed. Results and the 500-resource time budget are unchanged.
- `stackweight estimate` and `stackweight evaluate` draw one progress line on standard error
  when it is a terminal and the run takes over half a second; `--quiet` turns it off.
- `stackweight agent scan --wait` follows the scan on the server until it is estimated,
  showing its progress; it needs the `results.read` scope and exits 4 when the scan fails.
- The baseline's `evaluating` events on `GET /api/v1/scans/{id}/events` carry `step`,
  `done`, `total`, `progress` and `eta_seconds`. `POST /api/v1/scans/{id}/evaluate` takes
  `sweep=true` and `progress=TOKEN`; `GET /api/v1/evaluation-progress/{token}/events`
  streams that evaluation's progress, kept apart per caller.
- The web app shows this progress as a progress bar with words: in the upload card while
  the baseline evaluates, in a pill over the diagram and the scenario bar's line while an
  edit evaluates, as a percentage in the status bar, and in the sweep and heatmap charts
  while the sweep runs. Mock mode plays the same steps.
- An edited scenario is evaluated without its load sweep, and the sweep follows separately
  while the charts are open, so the figures come back sooner. Before, an edited scenario's
  sweep chart said "Calculating…" and never filled; without load definitions the charts now
  say there is no sweep.
- The load engine records `hops` in its routing result (and so in every evaluation's
  `load.routing`): how much of each action moves from one end to the next along the load
  definition's relations, by operation, with its unit, including where traffic enters from
  `internet` and leaves through a gateway to `internet`. Results without hops still load.
- Load flow, a fourth diagram view next to Network, Flow and Flat. Traffic enters on the left
  at one node per driver, moves through the services the load definition names, and ends at
  storage, databases or outside the stack. Line width follows requests per second (log scale
  with a floor) and the busiest lines print their rate; each node shows its utilisation at
  peak with its band, or a share bar, and its share of the stack's traffic; the top three
  bottlenecks are ranked, rank 1 marked "most load". Pick a driver under Trace, hover its
  entry or press Enter on it to draw only its path. Resources no traffic reaches are grouped
  as "Not on a traffic path". Keyboard navigation, both themes, and flow marks along traced
  lines that stop under reduced motion.

## [1.0.0.dev3] - 2026-12-23

### Added

- The scan diagram has three views next to "Jump to a resource": Network (containment
  frames), Flow (no frames, resources in request-flow layers left to right) and Flat (a
  sortable table of resources with type, zone, load meter and monthly cost with its share).
  The choice is a keyboard radio group and is remembered per user in the browser.
- "Try a bigger class" in the workspace inspector: for the first bottleneck, or any resource
  over 90%, `POST /api/v1/scans/{scan_id}/class-suggestion` compares bigger classes (same
  family from the price list, and every benchmarked class of the type) by capacity, resulting
  utilisation and monthly cost change, and suggests the cheapest one under 70%. "Apply as a
  scenario" sets the class as a scenario override; "Compare classes" shows the table. Classes
  without a known capacity or price say so instead of guessing.
- Hidden costs on the project overview: the baseline summary in `GET /api/v1/projects/{id}`
  and the project list carries `hidden_items` (the six largest hidden-cost rules with their
  monthly amounts, `null` when unknown) and `hidden_count`. Hidden-cost rules have a short
  `title` in the catalog.
- Scan history shows each scan's first bottleneck with its band swatch and percentage:
  `GET /api/v1/projects/{id}/scans` carries `summary` (monthly, coverage and the top
  bottleneck with `util_peak` and `saturation_scale`) from each scan's latest baseline
  evaluation, in a fixed number of queries.
- Agent key scopes. `POST /projects/{project_id}/agent-keys` takes `scopes`: `scan.submit`
  (the default) and `results.read`, which lets the key read its own project's scans and
  evaluations as a viewer can, so CI can fail a build on cost or load. Keys list their scopes
  and `GET /agent/whoami` returns them. Existing keys keep `scan.submit` only. A key calling
  an endpoint of its own project that its scopes do not allow gets 403
  (`agent_key_scope_missing`) instead of 404. The create-key dialog has a **Read results**
  choice and the keys table shows what each key may do.
- Project default regions: `default_regions` in the project settings names, per provider, the
  region priced for a resource whose region the stack does not say. The value is marked
  `default` in source badges and is part of the evaluation's input hash. The settings page
  has a Project card with the name, the slug, the default regions and the display currency
  (`display_currency`, US dollars only for now).
- Deleting a project from its settings page, after typing its slug. The server also removes
  the kept upload archives from disk, and the `project.deleted` audit event records the
  name and how many scans and agent keys went with it.
- Projects record who created them (`created_by`), and every project carries `mine`: the
  caller created it or holds a grant on it in their own name. The project list's filter is
  now **Mine** (it was **Editable**). Projects made before this release count as mine only by
  grant.

- Outgoing mail through Gmail (an app password on `smtp.gmail.com`), the Resend HTTP API or
  any SMTP server, picked with `MAIL_PROVIDER` (`none`, `smtp`, `gmail`, `resend`), with
  `MAIL_FROM`, `SMTP_SECURITY` (`starttls`, `tls`, `none`) and `RESEND_API_KEY` (or
  `RESEND_API_KEY_FILE`). Settings from older releases still work. The server refuses to
  start when a provider is missing a setting. `GET /api/v1/admin/mail` shows the provider,
  `POST /api/v1/admin/mail/test` and `stackweight-server mail test` send a test message.
  New page: Deploy, Email. The Komodo stack passes the mail settings through.
- Password reset by email. `POST /api/v1/auth/password-reset/request` answers the same for
  every address and mails a single-use link valid for 30 minutes (stored only as a SHA-256);
  `POST /api/v1/auth/password-reset/confirm` sets the new password and ends every session of
  the account. Both are rate limited. `GET /api/v1/auth/config` tells the sign-in page
  whether resets work. `stackweight-server reset-password` sets a password or prints a reset
  link on servers without mail.
- "Keep me signed in": `remember` on `POST /api/v1/auth/login` (and on the TOTP step and
  `GET /api/v1/auth/oidc/login?remember=true`) gives persistent cookies and a session that
  lasts `SESSION_REMEMBER_DAYS` (default 30) without the idle timeout.
- `POST /api/v1/orgs/{org_id}/invites/{invite_id}/resend` gives a pending invitation a new
  link valid for 7 days, expired ones included, and emails it.
- The audit log filters by `action_prefix`, `target_type`, `target_id` and `after`, pages
  without losing events recorded in the same instant (`before` with `before_id`), names
  each user actor (`actor_email`, `actor_name`) and lists its actions at
  `GET /api/v1/orgs/{org_id}/audit/actions`. `GET /api/v1/admin/audit` shows instance events,
  such as password resets, to superadmins.

### Fixed

- The scan diagram's Network view lays out compactly: frames pack by request flow (entry
  points at the top, data stores at the bottom, public subnets above private ones, regional
  services in a column beside the network), nodes keep the design's size and open readable
  (never below 80% zoom), edges route orthogonally around resources with shared exits, and
  edge labels sit clear of nodes, one per run of equal labels. Before, the stack opened at
  60% with tiny text, frames sprawled and edges crossed far more.
- A fresh installation had no prices until the first nightly refresh, so every cost line was
  unknown. The scheduler now queues a price refresh on start for each provider that has no
  prices yet. The Komodo stack takes `PRICING_REGIONS` to keep that first download short.
- Panning or dragging the diagram in Chrome left stale copies of edges on the canvas. Edges
  now fade with `stroke-opacity` instead of `opacity`, which Chrome composited into a layer
  clipped to each edge's small SVG box.

### Changed

- Diagram nodes, frames, edges and legend follow the facelift: hairline frames with mono
  labels, service tags, meters with printed percentages, the cost lens shows each node's
  monthly figure and share bar with a dashed amber outline when not fully priced, billable
  transfer edges are dashed amber, and the Bottlenecks lens keeps the meters beside its
  numbered badges. The charts open from the status bar as a sheet instead of a separate bar.
- Web: the organisation pages have their own tabs. Teams are cards with their members, and
  can be created, renamed and deleted; Invitations shows which are pending or expired and can
  resend one, which shows the new link; the Audit log filters by who acted, kind of action,
  action, target and time, shows the actor's name and email, and pages back by event.
  Instance administration has an Audit log tab for events outside any organisation.
- Web: Definitions puts the script beside the form, with a light code surface in the light
  theme. New Coverage page: what the latest scan could not price or had to assume, grouped by
  reason, with a field for each value, the effect of the fills on the monthly total, coverage
  and unpriced count before you apply them, and Apply saving them as a new scenario. Access
  has people and teams, agent keys (a dialog creates a key with an expiry) and recent changes;
  project Settings has its own page. Instance administration gains a Mail tab: the provider,
  sender and whether password reset works, and Send test email.
- Web: the scan workspace in the new look. The instrument row carries the scenario, the view
  (Load, Cost, Bottlenecks, Division), the monthly total with its range, coverage and the
  first bottleneck, with Compare and Save as scenario; exports sit in a menu. Drivers show
  their definition names with a log scale and decade ticks, the time profile as a bar chart,
  and Reset and Edit definitions. The diagram has floating search, zoom and fold controls,
  service tags on nodes and a floating legend; Division shows the flows from drivers through
  actions to resources, each in the band colour of its resource. The inspector has Load,
  Cost, Attributes and Why tabs and a peak-load readout. A status line counts resources,
  free, unpriced and assumed items. Keys 1 to 4 switch view, / jumps to the search, and the
  command palette lists every resource. Evaluation no longer dims text (which lowered its
  contrast); a progress line shows instead.
- Web: the projects page and the project overview follow the new sheets. Projects shows four
  readouts across projects (monthly with its range, hidden costs, weighted coverage, how many
  saturate at baseline), a filter, a show toggle and a sort; New project opens a dialog.
  The overview has the baseline readouts, the scan history with the monthly change from the
  scan before, and upload and agent cards. New Scans page.
- Web: a new app shell. The top bar has the organisation switcher, where you are, a search
  button for the command palette, the theme switch and the account menu; under it, tabs for
  the organisation (Projects, Members, Teams, Invitations, Audit log, Settings) or the project
  (Overview, Scans, Definitions, Benchmarks, Coverage, Access, Settings), each its own page.
- Web: the sign-in page is a drawing sheet with an isometric section through a stack, has
  "Keep me signed in" (also on the code step and for single sign-on) and a "Forgot it?" link
  when the server can send mail. New pages /forgot-password and /reset-password: the reset
  link is checked before anyone types, its token leaves the address bar once read, and a new
  password ends every session of the account.
- Web: a black and white look in light and dark themes. The ultramarine accent is gone;
  buttons, focus, selection, links and active tabs are ink, and colour is used only for load
  bands, cost going up or down, warnings and errors. New shared parts (styles/parts.css),
  dialogs, menus, tooltips and toasts on Radix primitives, a Ctrl+K command palette (cmdk) and
  GSAP motion that turns off with reduced motion. The definitions editor follows the theme.
- Sessions started without "Keep me signed in" now use browser-session cookies, which the
  browser drops when it closes. The server-side idle timeout and absolute lifetime are
  unchanged.
- `deploy/komodo`: no container runs once and exits any more. The `server` container gives
  the uploads folder to the app user itself before it drops to that user, and `cloudflared`
  is a normal service (no profile, which Komodo's Environment box can't switch on) with a
  health check. Caddy has a health check too.

## [1.0.0.dev2] - 2026-12-22

### Added

- `deploy/komodo`: a single-file Compose stack for Komodo UI stacks, with passwords from
  `.env`, bind-mounted data folders, LAN ports (HTTP and HTTPS) and an optional Cloudflare
  Tunnel container that reaches the app through the host's LAN IP.

### Changed

- The release workflow no longer runs the tests a second time. It checks that CI already
  passed on the tagged commit from a push to `main`, and waits for that run if it is still going.
- The image workflow runs the release's Trivy scan on every push to `main` and lists the
  findings in the job log when it fails.
- A release created first in the GitHub UI is kept: the release workflow adds the signed assets
  to it and keeps its title and notes.

### Removed

- The prebuilt macOS agent executable. Hosted macOS runners can wait a long time for a
  machine, which held up releases. Linux (x86_64, arm64) and Windows executables are still
  published; on macOS, `pip install stackweight` runs the agent from source.

### Fixed

- The web image installs current Alpine package updates, which fixes the busybox finding
  (CVE-2026-124747) that stopped the 1.0.0.dev1 release at its Trivy scan.
- The release's tag check now fails on a version mismatch. Its output went through `tee`
  without `pipefail`, so a mismatch passed and the changelog check failed with an empty version.

## [1.0.0.dev1] - 2026-12-22

### Added

- Workspace layout: the `stackweight` core package, the server package, uv workspace, ruff,
  mypy in strict mode, pytest with coverage, pre-commit hooks and a commit message check.
- Project files: Apache 2.0 licence, security policy, contributing guide, code of conduct,
  third-party notices and the first architecture decision record.
- Continuous integration: lint and type checks, core tests on Python 3.12 and 3.13 with a
  90 percent coverage floor, a ParsedStack schema check, security scans (Gitleaks, Semgrep,
  pip-audit), CodeQL, OpenSSF Scorecard and Dependabot. Every action is pinned by commit SHA.
- Release workflow that builds the wheel and sdist and publishes to PyPI through Trusted
  Publishing, and `docs/RELEASING.md`.
- `stackweight --version`.
- Attribute values that record where each value came from, and an `Unknown` marker that
  carries reasons through every calculation.
- Resource, edge and `ParsedStack` models with a published JSON Schema, and
  `stackweight schema export`.
- Safe zip extraction with path traversal, symlink, encryption, nested archive, entry
  count, streamed size and compression ratio checks.
- Stack detection for Terraform roots, Ansible roots and mixed stacks.
- Alias-limited safe YAML loader with Ansible Vault and `!unsafe` handling.
- Size and duration units and the 730-hour month.
- CEL expression wrapper with source, nesting and cost limits, reference listing and unknown
  propagation, on `cel-expr-python` (ADR-0002 records the comparison with other libraries).
- Terraform parser: file and override loading, expression evaluation, a built-in function
  subset, variable precedence, `count`, `for_each` and `dynamic` expansion, local and
  vendored modules, provider regions and data sources, reference edges, and golden test
  fixtures for AWS, Azure and GCP stacks.
- Price source interface, price selection with catalog tie-break rules and tiered pricing.
  Prices are `Decimal` and a lookup never uses another region's price.
- Load definition files: drivers, actions, operations and relations in YAML with CEL rates,
  checked for unit mistakes, unknown drivers, relation cycles and targets missing from a scan.
- Load drivers and action rates: per-entity rates normalised to per second, scenario driver
  values, a driver scale and an hourly time profile, with a derivation trace for every figure.
- Benchmark entries with a cited source and retrieval date, matched to resources by the most
  specific configuration, with project results layered over the library, capacity formulas
  from instance specifications, and importers for pgbench, sysbench, k6 and JMeter output.
- Load routing: each operation follows its relations (splits, `then` hops, cache misses,
  replicas and `via` gateways) to demand per resource and dimension at average and peak,
  data flows for the estimate engine (NAT processing, cross-zone transfer, egress), data-flow
  edges, and demand that no resource serves because its target is switched off or missing.
- Utilisation against benchmark capacity with low, mid and high bands, `not assessable`
  with a reason when no benchmark applies, bottleneck ranking and saturation scales
  (analytic for linear load, bisection otherwise).
- Load division per action and resource, usage for pricing from the catalog's usage
  mappings (which now name load engine dimensions), sweeps, a time-of-day series and the
  `LoadEngine` facade.
- Scenarios: overrides, toggles, added resources, attribute and variable fills (including
  instance counts for placeholder groups), the `Evaluator` that runs load and estimate
  together with an input hash, and scenario comparison. A performance test holds a synthetic
  500-resource evaluation to a 300 ms budget.
- Benchmark library with 17 entries for AWS, Azure and Google Cloud, each citing the page and
  retrieval date it was read from, `stackweight benchmarks validate` and a generated sources
  page.
- Price filters can leave out a variant with a `_not_contains` key, such as spot prices.
- Provider defaults fill attributes the code leaves unset, marked `default` or `assumed` with
  a reason, and never replace values from code, variables or overrides.
- Derived resources that a configuration implies, such as a multi-AZ database standby, one
  load balancer node per zone and instance root volumes.
- Resource graph building: catalog edges, zones worked out through subnets, and the diagram's
  provider, region, network, zone and subnet groups with security group hulls.
- Seed catalog for AWS, Azure and Google Cloud: 76 cost models, free types, provider
  defaults, edge rules, usage mappings, the 20 hidden-cost rules of the design and expansion
  rules, each citing the provider pages it was written from.
- Catalog format reference, a catalog contribution guide and a generated coverage page.
- Price fetchers for the AWS Price List Bulk API, the Azure Retail Prices API and the GCP
  Cloud Billing Catalog API, with streaming, rate limits, retries and resume points, and
  price snapshot files (gzip JSON Lines) checked against their row count and SHA-256.
- Estimate engine: line items with quantity, unit price, monthly cost, price SKU, snapshot
  id and the source of every input; unpriced items with a reason; resource states, totals
  by provider, category and service, and the coverage score.
- Hidden-cost rules for resources and data flows, shown as their own line items.
- Discounts and savings plan or reserved commitments as separate negative line items, a
  low and high cost range, and totals in a display currency at a manual rate.
- Catalog price filters accept `*` at the start or end of a value.
- Web app on mock data: sign-in with TOTP and SSO variants, projects list, project home with
  uploads and agent setup, the scan workspace (diagram, lenses, inspector, drivers, charts,
  coverage and unknowns drawer), the definitions editor, project access and agent keys,
  light and dark themes, and a `web` CI job.
- Documentation site built with MkDocs Material and deployed to GitHub Pages
  (`.github/workflows/pages.yml`), with install, Terraform parsing, architecture, security
  model and OpenSSF pages.
- Governance file, code owners, issue templates (bug, feature, catalog entry) with private
  security reporting linked, and a pull request template.
- Seven-day dependency cooldown for uv, npm, pnpm and Dependabot, and Dependabot updates for
  the web app.
- Reference documentation for the command line, the Python API and the ParsedStack format,
  and a page on verifying releases.
- Release workflow: `SHA256SUMS`, Sigstore build provenance attestations, a GitHub release
  with notes taken from this changelog, and PEP 740 attestations on PyPI.
- OpenSSF Best Practices passing badge (project 18398) with criterion-by-criterion evidence
  in `docs/openssf.md`.
- Atheris fuzz targets for the archive extractor, YAML loader, expression engine and
  Terraform parser, run on every core change and weekly (`fuzz/`).
- `stackweight parse PATH --out FILE` parses a directory or zip holding Terraform, Ansible
  or both into one `ParsedStack` file, with `--var-file`, `--var`, `--workspace` and
  `--extra-var`.
- Stacks with several Terraform or Ansible roots merge into one graph; addresses get the
  root's path when needed and Ansible addresses start with `ansible.`.
- Ansible project loading: playbooks with imports, plays, blocks, static task includes,
  roles with defaults, vars and dependencies, INI and YAML inventories, `group_vars` and
  `host_vars`, and Ansible Vault files and values marked as unknown.
- Sandboxed Ansible templating with Ansible's common filters; lookups, undefined variables,
  vault values and blocked templates become unknowns with a reason.
- Ansible variable precedence from role defaults to extra vars, with `set_fact` and
  registered results carried between tasks.
- Mapping files for `amazon.aws`, `community.aws`, `azure.azcollection` and `google.cloud`
  modules to canonical resource types, with loops, `when` conditions, `state: absent`,
  instance counts and `module_defaults`.
- Ansible resources linked by reference edges from registered results and resource names,
  with subnet, network, zone and region derived from linked resources.
- Atheris fuzz target for the Ansible parser.
- Release assets are signed with Sigstore (`*.sigstore.json` bundles).
- Server database layer: SQLAlchemy models for every table, the initial Alembic migration,
  UUIDv7 keys (ADR-0003) and one repository per aggregate.
- Server sign-in: email and password, sessions, sign-out, password change, and the
  `stackweight-server migrate` and `stackweight-server create-superadmin` commands.
- TOTP second factor with recovery codes, and an organisation setting that requires it.
- Single sign-on through OpenID Connect, linking accounts by provider identity or verified
  email, with sign-up only for organisations that allow it.
- Role-based access control: the permission table from the design, organisation roles,
  project grants to users and teams, agent keys limited to scan submission.
- Organisation, member, invitation, team and audit log endpoints. Invitation links are
  emailed when SMTP is configured, otherwise returned to the admin.
- Project, access grant and agent key endpoints, and `GET /agent/whoami`.
- `stackweight prices fetch`, `prices import` and `prices verify` build and check price
  snapshot files, and a price source reads them for offline estimates.
- `stackweight estimate PATH --prices FILE` prices a stack directory, zip or `ParsedStack`
  file, with `--usage` and `--adjustments` files and table or JSON output, and a golden
  estimate for the dating-app fixture stack priced with made-up fixture prices.
- Free resources record why they are free: listed as free by the catalog, or carried by
  their parent.
- Scan ingestion: zip uploads, gzip agent submissions, background parse and evaluation jobs
  on Dramatiq, and scan progress as server-sent events.
- Scan, diagram view, unknowns, scenario, evaluation, compare and CSV or JSON export
  endpoints. Scenarios use `ETag` and `If-Match`, and a stale edit gets 409 with the
  current version.
- Evaluation behind a small engine interface, with results stored and reused by input hash.
- Server evaluations run the core evaluator: load results with utilisation, bottlenecks and
  saturation scales are stored and returned when the project has a definition set, usage
  from the load is priced, and the sweep is computed by a background job. Interactive
  evaluations run in a pool of worker processes (`EVAL_PROCESSES`, `EVAL_WORKERS`).
  Scenario changes for addresses the scan does not hold are ignored and listed in `notes`.
- Definition set endpoints: versioned sets per project, compiled before each save, with
  compile errors returned as 422 problem details with `diagnostics`, and validation without
  saving, against a scan's resources when one is named (`MAX_DEFINITIONS_BYTES`).
- Benchmark endpoints: the shipped library, a project's imported results layered over it,
  and imports of pgbench, sysbench, k6 and JMeter output as `user_measured` entries
  (`MAX_BENCHMARK_IMPORT_BYTES`).
- `GET /catalog/options` lists the allowed values of a resource attribute from the active
  price snapshot, such as the instance types offered in a region, for the inspector's
  pickers.
- Price storage in PostgreSQL: snapshot refresh from the provider price lists, snapshot file
  import, a scheduler that queues refreshes, `GET /pricing/status`, `POST /pricing/refresh`,
  `POST /pricing/import`, and the `stackweight-server pricing` commands.
- The OpenAPI document, with problem responses on every operation, checked in at
  `apps/web/lib/api/openapi.json` with a CI check, and `stackweight-server openapi export`.
- Server configuration and HTTP API reference pages.
- Container images for the server (API and background worker) and the web app: multi-stage
  builds, base images pinned by digest, non-root user, health checks, no compilers at
  runtime (`docker/`).
- Docker Compose deployment in `deploy/compose`: web, API, worker, PostgreSQL 16, Redis 7 and
  an optional Caddy HTTPS profile, with named volumes, health checks, secrets as files, a
  secret generator and guides for homelab setup, reverse proxies, backups and upgrades.
- Container image CI: both images are built and the compose stack is smoke tested on every
  pull request; release tags publish amd64 and arm64 images to GHCR with SBOM and provenance
  attestations and cosign keyless signatures. Dependabot updates the base images.
- Web app connected to the server: a typed openapi-fetch client that sends the CSRF header
  on unsafe requests, sign-in with the TOTP step and single sign-on errors, sign-out,
  session checks that return to the page after signing in, invitation accept, and account
  settings for password change and TOTP enrolment and removal.
- Web organisation settings (members, invitations with a copyable link, teams, audit log
  filtered by actor and action, general settings), the organisation switcher, creating
  organisations and projects, and project access grants and agent keys, all on the server's
  endpoints. Controls follow `my_permissions`. `docs/getting-started/web.md` lists which
  screen uses which endpoints.
- Published vCPU and memory figures for Azure VM sizes (B, Dv3, Dsv3, Dv5, Dsv5, Dasv5) and
  Compute Engine predefined machine types (E2, N1, N2, N2D, N4, T2D, C3), each family citing
  the provider page it was read from, so spec-based cost components for those providers can
  be priced.
- CI checks the licence of every Python and web runtime dependency, and
  `THIRD_PARTY_NOTICES.md` lists the weak copyleft components and how they are used.
- Scan agent: `stackweight agent login`, `scan` and `status` parse a stack locally and send
  only the gzip `ParsedStack` to a server's agent endpoint, with a `--dry-run` that writes
  what would be sent. Settings come from flags, environment variables or `agent.toml`.
- Standalone agent executables built with PyInstaller for Linux (x86_64, aarch64), Windows
  (x86_64) and macOS (Apple silicon), smoke tested in CI and published with each release.
- `docs/getting-started/agent.md` with GitHub Actions and GitLab CI examples.
- Web benchmarks screen: the library with sources, filters and method marks, the project's
  own entries with the library entries they replace, and an import form for pgbench,
  sysbench, k6 and JMeter output that shows the parsed entries before saving, on the
  server's benchmark endpoints.
- Web instance administration for superadmins: price snapshot status per provider, refresh
  and snapshot import on the server's pricing endpoints, a user list where accounts can be
  disabled, enabled, made superadmin or demoted, and an organisation list with member and
  project counts.
- Web scans, uploads, the scan workspace and scenarios on the server's endpoints: the scan
  list with upload progress and parse events, the diagram, unknowns, scenario create, save
  and delete with version checks, inline evaluation, compare and export. Load results map
  to the lenses, inspector and charts: utilisation per resource and dimension with the
  benchmark behind each capacity and its derivation trace, bottlenecks with saturation
  scales, data flow rates, the division matrix, the sweep and the time-of-day series.
  Scenario time profiles are sent as 24 hourly multipliers (flat, evening peak, business
  hours), and an unset peak factor leaves the definition's value in force.
- Web definitions editor on the server's definition set endpoints: it opens the project's
  default set or the most recently changed one, validates against the latest scan, and
  saves each change as a new version; a project without a set creates one on its first
  save. Resource attribute pickers read `GET /catalog/options`.
- The web image calls the API by default (`STACKWEIGHT_MOCK=0`); build it with
  `--build-arg STACKWEIGHT_MOCK=1` for a demo on fixture data.
- Web loading skeletons, a Try again button on load errors, and empty states that say what
  will appear; axe checks in the unit tests and new Playwright specs for headers, CSP
  violations and the skip link.
- `stackweight evaluate PATH --prices FILE --definitions FILE` runs the load engine and the
  estimate together from the command line, with `--scenario`, `--usage`, `--adjustments`,
  `--benchmarks` and `--sweep`. The table shows the total, the top bottlenecks with peak use
  and saturation scale, unserved demand and not-assessable pairs by reason; JSON is the
  canonical evaluation, with a golden file for the dating-app fixtures.
- The evaluator takes usage figures entered by hand, which replace the load's figure for
  the same address and key; the input hash covers them when given.
- Documentation: an "Evaluate load and bottlenecks" guide and the `evaluate` command in the
  command-line reference.
- Data source assumptions from the built-in catalog now reach the parser, through
  `parse_stack` and the server's parse job. The catalog assumes `aws_region` from the provider
  region, and zone names for `aws_availability_zones` (us-east-2) and `google_compute_zones`
  (africa-south1), each marked `assumed` with its reason and source page. Assumptions can be
  per region, can fill in `{region}`, and turn off when the configuration sets an argument
  that changes the result. A data source that gets no assumed values says why in its reason.
- Release assets: CycloneDX SBOMs for the core package, the server and the web app, the
  OpenAPI document, the `ParsedStack` JSON Schema, and AWS and Azure price snapshots (GCP
  when a pricing key is set), all listed in `SHA256SUMS`, signed with Sigstore and covered
  by the build provenance attestation.
- The release workflow runs the server and web app tests as well as the core tests, and
  scans both images with Trivy before they are pushed, failing on HIGH or CRITICAL findings
  that have a fix and uploading the findings to code scanning.
- Link check of the README and documentation with lychee in CI (`.lychee.toml`).
- End-to-end workflow: Playwright (Chromium) runs the web specs in mock mode, and
  `tools/ci/compose-e2e.sh` starts the compose stack from images built from the commit,
  runs an agent smoke test (`stackweight agent scan` with a key made through the API) and
  then the stack smoke spec (sign in, organisation, project, upload of the dating-app
  fixture, workspace, lenses, inspector) and the RBAC spec against it.
- `tests/e2e/rbac.spec.ts`: viewer, editor, maintainer, organisation admin and superadmin
  each see only their controls, in mock mode and against the stack, where the server is
  also called with each role to confirm that it refuses the same actions.
- Instance administration endpoints for superadmins: `GET /admin/users`,
  `PATCH /admin/users/{user_id}` (disable or enable an account, which ends its sessions;
  grant or revoke superadmin) and `GET /admin/orgs`. The last enabled superadmin cannot be
  disabled or demoted, nobody can disable themselves, and every change is audited.
- The project list and `GET /projects/{project_id}` carry `baseline`, the latest baseline
  evaluation's monthly total and range, hidden costs, coverage score, unpriced and assumed
  counts, top bottleneck with its peak utilisation, and when it was evaluated. The list
  reads these for every project in one query. Web project cards show them, with the top
  bottleneck coloured by its utilisation band.
- Web project settings for upload retention, per-provider discounts and commitments, saved
  through `PATCH /projects/{project_id}`; read only for anyone without
  `project.settings.update`.
- The definitions script view is a Monaco editor bundled with the app: YAML highlighting,
  schema checks as you type against `apps/web/lib/definitions/schema.json`, the server's
  diagnostics as markers on their lines, light and dark themes from the design tokens, and
  Escape then Tab to leave the editor. A plain textarea remains as the fallback when Monaco
  cannot run. `stackweight schema export-definitions` writes the schema from the core
  models, and a core test (run in the schema-check CI job) keeps the checked-in copy current.
- The organisation project list returns each project in full, with `settings`,
  `my_permissions` and `my_role`, the caller's effective project role (organisation owners
  and admins count as maintainers; otherwise the highest direct or team grant). The server
  computes them for the whole list with one grant query, under the same rules as the
  single-project check, and `GET /projects/{project_id}` carries `my_role` too.

### Fixed

- The web projects list fetched every project one by one to read the caller's permissions
  for the role badge. It now uses the list response alone, and opening a project no longer
  fetches it a second time.
- Listing a project's definition sets ran one query per set to read its versions, and
  replacing a project's grants ran one membership query per listed user. Both now read
  everything in one query. Tests keep the project, organisation, member, scan, scenario
  and definition set lists at a fixed number of queries.

- Screenshots of every main screen in light and dark at 1440 by 900 in
  `docs/assets/screenshots/`, shown in the README and the web app guide; `pnpm screenshots`
  refreshes them. `tools/ci/compose-e2e.sh` can run its Playwright step from the Playwright
  container image (`E2E_PLAYWRIGHT_IMAGE`).
- The definitions editor's YAML worker never started on Monaco 0.55, so schema checks,
  completion and hovers silently did nothing; an adapter now starts it the way Monaco's
  full entry point does.
- A scan whose evaluation has no load result (no usable definition set) took the whole
  workspace down when the charts dock drew an empty radar. Empty load charts now say what
  is missing, and a chart that fails to draw shows a note instead of breaking the page.
- Searching the diagram selected the resource but left focus in the search box; the found
  node now takes focus once the inspector has opened.
- The header named a scan by its id against a server; it now shows the scan's number.
- The compose end-to-end test's agent smoke gave the Playwright smoke test's administrator
  an organisation, so that test could never reach the create organisation form.
- Workspace and screen polish from the first screenshots: the charts dock starts closed,
  the diagram opens at a readable zoom, the switch thumb no longer covers its label, the
  why tree rows meet the 24 px target size, and agent commands, benchmark filters, scan
  history and the sign-in drawing no longer overlap or clip.
- The Docker Compose deployment ran no pricing worker and no scheduler, so neither scheduled
  nor manual price refreshes ever ran. It now has a `pricing-worker` service, the only one
  with outbound internet access (on its own `egress` network), and a `scheduler` service,
  both with the same container hardening as the worker. The server image entry point gains
  the `pricing-worker` and `scheduler` commands, and the compose smoke test checks both.
- The server's PostgreSQL price source returned no machine size for Azure and GCP, so
  vCPU and memory based components stayed unpriced on the server. It now reads the
  published size files shipped with the core package.
- GCP Cloud SQL instances had no machine size because only `machine_type` was read. The
  tier in `settings[0].tier` is now read too, and custom tiers
  (`db-custom-<vCPUs>-<memory in MB>`, such as `db-custom-2-7680`) give their size from the
  name.

- Dependabot updates for the web app failed because pinned and locked versions were younger
  than the 7-day cooldown that pnpm enforces; the pins now predate it and CI resolves the
  lockfile again under the cooldown.
- The pip-audit job exported an empty requirements file and so audited nothing; it now
  audits every workspace package and dependency group with hashes.
- The web app's coverage and unknowns drawer was missing from the repository because an
  ignore rule matched every `coverage` folder; the components are restored with tests.
- `chomp` in the Terraform function library no longer uses a regular expression that can
  backtrack on long runs of newlines (CodeQL alert).

### Security

- Codacy findings fixed: the GCP fetcher's page tokens default to `None` rather than an empty
  string, the container health check opens only HTTP(S) URLs, agent retry jitter comes from
  `secrets.SystemRandom`, and Pylint and markdownlint findings are fixed in code, or disabled
  on the line with a reason where the check does not fit.
- The web image runs on Node.js 24 (long-term support) and Compose on Redis 8; Node majors
  are moved by hand rather than by Dependabot.
- Codacy analysis (Bandit, Pylint, ESLint, Lizard and markdownlint) on every push, pull request
  and weekly, each tool uploaded to code scanning under its own category, with no project
  token needed (`.github/workflows/codacy.yml`, `.codacy.yml`).
- The single sign-on browser cookie holds its flow secret encrypted with the server's
  Fernet keys, and the second-factor challenge token stays in memory in the web app instead
  of sessionStorage (CodeQL clear-text storage alerts).
- The definitions page's Content-Security-Policy allows inline `<style>` elements without
  the nonce (`style-src-elem`), for the Monaco editor's run-time styles. Scripts still need
  the nonce, and every other page keeps the strict style policy. The web app pins DOMPurify,
  which Monaco uses for hover text, to 3.5.1 through a pnpm override, past the advisories
  that affect the version Monaco requests.
- The agent key is read from `STACKWEIGHT_AGENT_KEY`, a key file or the operating system
  keyring and is never written to the configuration file or printed. The agent requires
  HTTPS (plain HTTP only for localhost with `--allow-http`), does not follow redirects,
  uses bounded timeouts and does not resend a submission that may have arrived.
- Agent executables are listed in `SHA256SUMS`, signed with Sigstore and covered by the
  release's build provenance attestation.
- CI tools (Semgrep, pip-audit, twine) are installed from hash-pinned requirement files with
  `--require-hashes`, and the Gitleaks image is pinned by digest.
- Security policy states supported versions, response and fix times, disclosure and scope.
- Passwords are hashed with Argon2id (64 MiB, 3 iterations, 4 lanes) and rehashed on sign-in
  when the parameters change.
- Session, invitation and second-factor challenge tokens are 256-bit random values; only
  their SHA-256 is stored. Session cookies are `HttpOnly`, `Secure` and `SameSite=Lax`, expire after
  12 hours idle or 7 days, and end on sign-out and password change.
- Unsafe cookie-authenticated requests need a CSRF token that matches both the cookie and the
  session.
- Sign-in, second factor, password change and invitation acceptance are rate limited.
- Uploads and agent payloads are size-limited while they are read; agent payloads are
  checked against the schema with unknown fields refused, and each agent key is rate
  limited. Scan failures are recorded as plain messages without traces or file contents.
- A price refresh that loses more than 20 percent of a service's rows is refused unless
  forced, and the active prices stay in place.
- CSV exports prefix text cells that spreadsheets would run as formulas.
- The web app sends a Content-Security-Policy with a per-request nonce (no inline scripts
  or styles without it, no plugins, `frame-ancestors 'none'`), HSTS over HTTPS,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `X-Frame-Options`,
  `Cross-Origin-Opener-Policy` and a `Permissions-Policy`.
- Every other request body is limited to `MAX_REQUEST_BODY_BYTES` (10 MiB by default),
  counted while it is read, and scan progress streams close after 30 minutes.
- TOTP secrets are encrypted at rest with Fernet keys from `SECRET_KEY_ENCRYPTION`; each code
  works once.
- Agent keys are stored as a prefix and a SHA-256 hash and compared in constant time.
