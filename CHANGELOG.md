# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html), written as PEP 440 versions
for Python packaging. 1.0.0 is the first stable release; the 1.0.0.devN pre-releases that
came before it are summed up in its entry.

## [Unreleased]

### Added

- 49 more Azure types have a price, from Azure's own price list, and a cluster on Azure Local is counted as part of it. Before, they were
  named as known but without a price. Among them:
  - AI: model deployments by their tokens or provisioned units, for the GPT, o-series and embedding models that Azure sells
    itself, and the accounts for speech, language, translation, documents, pictures, faces and content safety.
  - Analytics and data: Fabric, Analysis Services, Stream Analytics, Purview, Data Share, managed Cassandra, and the licence of SQL Server
    on a virtual machine, by the edition of its image.
  - Hybrid and migration: Azure VMware Solution, Azure Local, Stack Edge, SAP systems, Azure Arc, Site Recovery and Database Migration.
  - Messages and devices: Communication Services, bots, Web PubSub, Fluid Relay, IoT Central, Digital Twins and Defender for IoT.
  - Health, maps, video, Grafana, Route Server, Confidential Ledger, load and browser tests, and code signing.
- What people send these services is not in the code, so it is worked out with a range and a reason, like every other figure that nobody gave.
- Free amounts of Azure Arc, Azure Health Data Services and Azure Maps are taken off once for each subscription.
- ARM and Bicep files give the size of a Grafana workspace, the type and cluster of a Stream Analytics job, the disks of a Cassandra data center, and
  the kind of a web test.

### Changed

- 26 Azure types are left without a price. The page [What is missing](https://morpheuslord.github.io/stackweight/benchmarks/missing/#azure)
  gives the reason for each: 21 are sold by other companies through the Azure marketplace, and for
  the others no price was found in Azure's list.

### Fixed

- A price that Azure changes at the turn of a month showed as not priced. Azure's list then holds the old price and the new one side by
  side, and both fitted. Only the one that holds on the day of the pull is taken now. Spot machines were hit first, on 1 January 2027.
  Every version so far has this fault, and the next pull after the upgrade puts it right.
- The weekly check of Azure's prices stopped at the first file of figures in which one differed. It compares every file now, and
  names a price that Azure files outside any region when the catalog would look for it in one.

## [1.1.0.dev2] - 2026-12-31

The second test release of 1.1.0, a pre-release like the first: `pip install stackweight` and the images named `latest` stay on
1.0.2. It has everything of 1.1.0.dev1 below, and the sign-in to your clouds on the project's own page. Response
times in a spike are closer too.

An upgrade from 1.1.0.dev1 needs only the new version, and a backup if you may want to go back. No code is read differently, so
nothing has to be scanned again. From 1.0.2, [some projects do](https://morpheuslord.github.io/stackweight/deploy/backups-and-upgrades/#what-to-scan-again-after-an-upgrade).

### Added

- [Sign in to your clouds](https://morpheuslord.github.io/stackweight/deploy/security-scan/) for the security map on the project's
  **Security** page instead of in `.env`: AWS, Azure and Google Cloud, each with OpenID Connect or with a stored key. With OpenID
  Connect there is no key anywhere: the page has the commands that make your cloud trust the server for this one project, and
  the server signs a token of 20 minutes for each scan. A stored key is encrypted and never shown again. Each environment can have
  a sign-in of its own.
- One scanner key for all projects, under **Instance administration**, **Scanner**. One scanner then reads any number of accounts, and
  only `COMPOSE_PROFILES=security-scan` and `SCANNER_KEYS` are left in `.env`. A sign-in in `.env` goes on working with a key of the
  project.

### Changed

- The cloud scanner's image has [cloudg 1.1.0](https://github.com/morpheuslord/cloudg/releases/tag/v1.1.0). Scans from the server now
  settle what 1.0.2 left open: policies with conditions, Block Public Access, IPv6, the own firewalls of Azure's databases and
  queues, and firewall policies on Google Cloud.
- A group whose load is close to its target grows by chance now and then, and shrinks again. The range of a spike covers both counts
  now, the one with the additional instance and the one without. With one it may hardly have a queue where without it has one for minutes.
  In 60 spikes that had not been used before, 80% of a simulator's figures fall into the range, up from 77%.

### Fixed

- A Kubernetes autoscaler that follows a metric of the pods, such as requests a second, added too many in 1.1.0.dev1: when pods
  joined, the higher figure of those before was taken for all of them. One stack went to 12 pods where a simulator has 9.
- An alarm that looks at an average of several minutes, as those of Azure do, adds an instance by chance about twice as often as
  it was said to. One that needs three readings in a row does it a little less often.
- A managed instance group on Google Cloud read the CPU use of a minute the moment that minute ended. Google gives no time for this, and
  half a minute is assumed now (`mig.delay_s`), so its new instances come a little later in a spike and the queue is longer.
- Workers that follow the length of a queue were added up to half a minute too late in 1.1.0.dev1, so the longest wait came out
  too long, by 40% in one system. The length is read at one moment, and not averaged over a minute like the use of a CPU.

## [1.1.0.dev1] - 2026-12-30

A test release of 1.1.0. It is a pre-release: `pip install stackweight` and the images named `latest` stay on 1.0.2, and
Homebrew starts with 1.1.0.

Prices nearly every type of AWS, Azure and Google Cloud, works out the usage figures that nobody gave, and takes your own
prices. Shows what of your running cloud is open to the internet, as an option. Comes to the Mac with Homebrew, and to a pull
request in one step. Counts work that is always there as it is, and says in one line what is wrong with a file.

An upgrade from 1.0.2 needs the new version and a backup, because 1.0.2 can't open the database afterwards. Costs can change
where a usage figure was missing: the total says how much of it is worked out, and `worked_out_usage: false` leaves it out. See
[From 1.0.2 to 1.1.0](https://morpheuslord.github.io/stackweight/deploy/backups-and-upgrades/#from-102-to-110).

### Added

- macOS executables in every release, for Apple silicon and for Intel. They need no Python and are signed like the
  others. See [Get the command](https://morpheuslord.github.io/stackweight/getting-started/agent/#get-the-command).
- `brew install morpheuslord/stackweight-tap/stackweight` on a Mac, with tab completion for bash, zsh and fish.
- A [GitHub Action and a GitLab template](https://morpheuslord.github.io/stackweight/getting-started/pull-requests/): one step
  or one `include` comments on every pull request, holds it to your limits, and records the scan after the merge. Both run
  the new command `stackweight ci`, which finds out by itself what the build is for.
- `--require-tag` on `scan`, `push`, `compare` and `ci` ends a build when a resource misses a tag, next to `--fail-if`:
  `owner`, `env=prod|staging`, or `backup=daily for aws_db_*` for some types. It works for every format, counts the default
  tags of a provider, takes labels on Google Cloud and Kubernetes, and needs no server and no prices. The comment names each
  resource with its file and line.
- Reports of a [wrong or missing price](https://morpheuslord.github.io/stackweight/catalog/report-a-price/). An issue form asks
  for what decides the price; a program works it out again, compares it with the provider's official list, and answers on
  the issue. `stackweight report price` fills the form in from your stack and leaves out names, accounts and secrets.
- [Fixes for a price](https://morpheuslord.github.io/stackweight/catalog/fix-a-price/) come with a file that proves them and
  stays as a test. `stackweight report fix` checks it, and so does every pull request: without the change the wrong amount has
  to come out, with it the right one, also with the whole official list.
- A form and a [guide](https://morpheuslord.github.io/stackweight/benchmarks/take-part/) to compare Stackweight with a real bill or
  a real load, and `stackweight report bill`, which writes the lines for it.
- An early version of the [security map](https://morpheuslord.github.io/stackweight/getting-started/security-map/), an optional
  step after a deployment that is off by default. Nothing else in Stackweight uses it or needs access to an account:
  [cloudg](https://github.com/morpheuslord/cloudg) reads your account, and `stackweight security` shows what runs over your
  code. It works out on AWS, Azure and Google Cloud whether the internet really reaches a resource (address, route, network
  rules, firewall and listener all have to be open), says which of them closes it, and lists where the running cloud differs
  from the code. What cloudg reports and these facts do not bear out is listed apart, with the reason. What was not read is
  shown as not known, never as closed. Everything that comes from one change is one problem, with what to do about it: fix
  now, fix soon, look at it, or fine. With a Terraform state it also says whether the cloud was changed by hand or the code
  is not applied yet, and what the code tells Terraform to leave alone (`ignore_changes`) is no difference. Before a rule
  goes away, it says who of your own stack comes through it and needs a rule of its own first. The ways that cloudg says an
  attacker could take are checked on AWS step by step, and one step that is closed closes the whole way.
- The security map in the web app: a **Security** tab with what to fix first and why, and a **Security** lens on the diagram
  that marks what is open now. Both are there once a project has the map on, and it is off by default.
- [Scans of the running cloud in the background](https://morpheuslord.github.io/stackweight/deploy/security-scan/), off by
  default: the compose profile `security-scan` starts a container with cloudg, Prowler, Checkov and Trivy, the only part that is
  signed in to your cloud. Starting a scan returns at once, and it can be watched, cancelled and put on a schedule. A project
  has one scan at a time, an account too, and a restart of the server or the scanner loses nothing. The last good map stays
  until a new one is complete. `stackweight security --push` sends a map from a terminal, and `stackweight agent scanner` runs
  the scanner without a container.
- `stackweight security --logs` and the scanner's setting `SCANNER_LOGS`, both off by default:
  [GVA](https://github.com/morpheuslord/GPT_Vuln-analyzer) reads flow logs, load balancer logs and CloudTrail of AWS, and the map
  says who made a change and whether anybody outside used what is open. Only counts are kept, for 30 days.
- With a cloudg newer than 1.0.2, the security map settles far more by itself: who a policy with conditions lets in to a bucket,
  queue, topic, function, image repository, OpenSearch domain or REST API; Block Public Access of a network with its
  exclusions; machines with an IPv6 address; the address lists that AWS keeps; the ranges of an EKS control plane; the own
  firewalls of Azure's databases, Redis, Service Bus and Event Hubs; firewall policies on Google Cloud in their order, instance
  groups behind a load balancer and the DNS address of a GKE cluster. AWS WAF is shown on the way in. What two scanners say
  about one resource counts once when it is plainly the same thing.
- The security map works with cloudg 1.0.2 and older, and says so when one of them read the account: which answers are weaker,
  and which are "not known" only because of that.
- A problem of the security map can be left as it is, with a reason and an end date: `stackweight security --accept` in the
  terminal, **Leave it as it is** in the web app. It is a problem again when it changes, gets worse, or its day is over. With
  `--push` both are one list.
- The security map keeps one reading for each environment. `stackweight security --push --env prod` and a scanner with
  `SCANNER_ENVIRONMENT=prod` fill it, and a scan of the code gets the map of the environment it was read for. The general
  reading stands in for the others.
- A problem of the security map says what the open resource costs and carries in the estimate, and names Twingate, Tailscale or a
  tunnel when one leads there already. With logs, a door that somebody on the internet has used is more pressing, and what GVA's
  own rules say about the logs is listed apart.
- The scanner's container has a read-only file system, and a release stops at a critical hole with a fix in its image unless it is
  listed with a reason.
- Usage figures that nobody gave are worked out from the stack and its load, so an estimate leaves far less without a price:
  what AWS Config, GuardDuty, Security Hub, Inspector and Macie look at, the logs and files that resources write to their
  log group, bucket and key, and a stated light use for the rest. The total says how much rests on them, between which
  lowest and highest cost, and why, and its range includes that. Azure and Google Cloud have the same. Your own figure or a
  load definition always wins; `worked_out_usage: false` switches it off.
- Logs are priced where the code does not say who sends them: what a Log Analytics workspace takes in, with Microsoft Sentinel or
  without, the network, load balancer and DNS logs of Google Cloud and the bucket or topic its log sinks write to, and the logs
  an EKS cluster or a database sends to CloudWatch. A type with nothing to bill says why it is free, and a test finds any that
  shows nothing at all.
- The protection plans of GuardDuty are priced at the detector: S3, EKS, Lambda, RDS, malware and runtime.
- Few types are left without a price. Of those that the Terraform providers document, the catalog does not know 112 on AWS
  (266 before), 1 on Azure (162) and 81 on Google Cloud (707). Every other one has a price, is free, or says what to add. New
  ones are Bedrock agents, AppStream and Shield Advanced, Defender for Cloud, Microsoft Sentinel and DocumentDB, and Security
  Command Center, NetApp Volumes and TPUs.
- Prices for more of Azure: Logic Apps, Batch pools, Machine Learning compute and registries, dedicated profiles of Container
  Apps, WCF relays, alerts by text message and call, every hardware of SQL Database, the second burstable series of PostgreSQL
  and the extended support of MySQL. A container group or app now counts all of its containers.
- [Your own prices](https://morpheuslord.github.io/stackweight/getting-started/own-prices/): enter one where a resource has no
  price, in the app or in the adjustments file, with its unit, currency and where it comes from. It is marked as yours in
  every estimate, stays when prices are pulled, and takes the place of a pulled price only where you say so.
- Twingate and Tailscale are read from their Terraform providers and priced: one account for the whole stack, on the lowest
  plan with room for its people, with prices from their pricing pages.
- `stackweight access` and the Access tab show the ways in that are not open to the internet: who gets in through Twingate,
  Tailscale or a Cloudflare tunnel, to which resources, and what runs the connector. See
  [Private access](https://morpheuslord.github.io/stackweight/getting-started/private-access/).
- A price pull reads each service on its own: one that fails keeps its last prices, with their age, while the others are
  updated, and files that did not change are not downloaded again. `PRICING_SCHEDULES` gives a provider a time of its own.
- AWS Compute Savings Plans are priced from the rates AWS publishes, for shared machines and Fargate, without a `discount_pct`.
- A page that says [what is missing](https://morpheuslord.github.io/stackweight/benchmarks/missing/): types and charges without a
  price, and what is known to be off. `stackweight catalog missing` writes the part about prices.
- Google Cloud's costs are in the [benchmarks](https://morpheuslord.github.io/stackweight/benchmarks/), against a separate bill.
- A scenario takes monthly usage figures in `usage`, by address and usage key. The Coverage page and drawer give them for all
  resources at once or one by one.

### Changed

- Smaller wording fixes in the web app: a chart says "primary standby" for the copy of a database, a single block reads "1
  entry", a full coverage says "nothing to review", and pointing at the source of a value says what the word means.
- The list of projects takes a third of the time with 300 projects and 30,000 scans, and no longer holds up everybody
  else: with 25 people at once, half of the pages are there in 0.6 seconds and not in 3.5. The
  [figures and the method](https://morpheuslord.github.io/stackweight/benchmarks/speed/) are on the docs site, and
  `tools/measure_people.py` repeats them.
- The Coverage page lists each thing once and only what a price or a limit depends on: usage figures first, by what they add to
  the bill, then values the code leaves open, then what has no price. Names, tags, policies and secrets are not asked for.
- The range of a response time in a sudden spike covers when scaling notices the spike, which nobody can line up with the load. It
  holds from the first seconds until the last queue has gone, and no longer ends when the new instances serve. In 60 spikes that
  had not been used before, 77% of a simulator's figures fall into the range, up from 28%.
- An autoscaler of pods noticed a rise up to 7 seconds earlier or later depending on the second at which the load profile rises. It
  takes the average time now, whatever the second.

### Fixed

- A Terraform file with a block name used as an argument, such as `dynamic = 0`, stopped the whole scan with an error. The
  rest of the file is read now.
- A stack that was uploaded as a zip and later sent from a terminal in its repository was counted twice, as two
  deployments. The terminal now finds the uploaded one and goes on from it. Where 1.0.2 already counted a project twice, the
  next push from that repository makes it one again.
- The list of hidden costs names each cost once, with how many resources it is on, and leaves free allowances out. A
  resource's cost lines say where the traffic goes, so that two lines of the same kind can be told apart.
- Shares in the summary by region, network and kind could pass 100% with free allowances, and it counted parts such as
  listeners as one more load balancer.
- A project without a described load no longer says that nothing is near its limit: it says that this is not known. A
  total that isn't known has no range next to it.
- Limits, drivers and uploads show their real units, and suggestions name limits in words.
- The note about prices still downloading names only the providers that the project uses.
- The inspector opens on the part of the resource that the map shows: cost, access or security.
- Members no longer see tabs that they can't open, and viewers no button to add a deployment. A project that can't be
  opened says so on its load definition page, which was blank.
- A new key for the security scanner says where the scanner reads it.
- `stackweight diff` writes "api-1 and 3 more" for four servers that changed together.
- Tags of more CloudFormation types keep their names as written, among them hosted zones, file systems, user pools and launch
  templates. The list of tags that Ansible's module for Auto Scaling groups takes is read too.
- `stackweight prices fetch` and the server's price refresh gave up after half a minute when a price site said that
  it had too many requests, as Azure's does during a full download. They wait for up to 20 minutes, go slower
  after it, and the command says that it is waiting.
- Containers close to or above their CPU limit under a load that rises, such as pods before new ones are ready:
  the queue was taken as shorter than it is just below the limit, so too few requests were refused and response
  times at the peak came out up to a quarter too high.
- On Windows, a project with several CloudFormation templates (or several roots of any framework but Terraform)
  showed each of them empty, at no cost: their paths were written with backslashes, which no address has.
- A file that can't be read no longer stops a scan or a push when it is in a folder that the project ignores,
  or outside the folders asked for. A pattern in `ignore` that names a folder, such as `*/examples`, now leaves
  out everything below it too.
- A CloudFormation parameter file written as a list, as the AWS CLI takes it, stopped the scan of a project that
  also has Terraform. Terraform now leaves it to the templates. A `.tfvars.json` file that holds no object is named
  in a warning.
- A Lambda function that a load never calls had no price, because its run time was not known. It costs nothing.
- The logs of a Lambda function or a flow log were asked for twice, there and on their log group, so one of the two
  stayed without a price. The figure on either of them is now enough.
- A file with values (`--var-file`) goes only to the code that it is for, in every format: a parameter file for
  Azure is no longer a mistake to Terraform, nor a Helm values file one to CloudFormation. One that is for nothing
  in the project is named in a warning, and so is one that no reader can read, once and with what was expected.
  `stackweight parse`, `scan` and `push` print these warnings.
- An error that a command did not expect ends in one line that says what was being read, not in a page of
  traceback. `stackweight --traceback` or `STACKWEIGHT_TRACEBACK=1` shows the traceback for a bug report.
- Objects or lists nested thousands deep in a variable file, or in Terraform's list of modules, stopped a scan.
- Scans and projects that 1.0.2 or older saved on Windows with backslashes in the folders of their deployments are
  read as if they had slashes, and each deployment has its resources again.
- `stackweight parse` stopped on Windows when a stack has characters that the system's own code page lacks.
- How many users a system holds was too low with work that is always there, such as containers that run all day:
  it was taken to grow with the users. An action whose rate has no count driver in it now stays as it is, as it
  already did in the saturation scale. One with a `steady` shape of its own in the load profile is no busier at the
  peak either, and asks for no more pods or nodes in a cluster then. See [Work that is always there](https://morpheuslord.github.io/stackweight/definitions/#work-that-is-always-there).
- The line with the version under the sign-in form started in the middle of the page. It is centred now, and a long
  version no longer makes the page scroll sideways on a phone.
- Azure prices that were not found or were taken from the wrong row: API Management v2, protected machines and vault storage
  of Backup, HDInsight nodes, most series of MySQL flexible servers, Traffic Manager, ExpressRoute gateways, and Linux
  machines of sizes that Cloud Services sells too. The free amounts of Container Apps are taken off.
- Google Cloud prices are matched by their real names, units and regions: a price per second or per GiB hour is turned into
  the unit that is counted, and a region's own price goes before one for a whole continent. An unknown service no longer
  stops the download of the others.
- The runs of CloudFront Functions had no price with a real price list, because a price pull left out their row.
- Members, bindings and policies of IAM on many Google Cloud resources were shown as not priced. They are free.
- A resource with a price for some of its charges, such as the hours of an interface endpoint, was counted as not priced. It
  is counted as priced, and as one of those priced only in part, which take their share off the coverage.
- A load balancer under a load had no price for its capacity units until someone gave its open connections.
- The JSON of `data.aws_iam_policy_document` is worked out from the code in place of "requires live lookup". Only what a
  statement does not know, such as the id of the account, stays open.
- The slowest answers of an overloaded container with a CPU limit were far too fast. Its threads share the CPU time, so work that is
  three times as long also waits three times as long. In one spike the 95th percentile was 46 seconds where a simulator has 126;
  it is 113 now.
- When instances join while others have a long queue, a request that comes to an old one waits for all of it and the others don't
  wait. The average was right, but the 95th percentile showed about the average.
- An alarm of an EC2 group or an ECS service went off up to 40 seconds too early in a spike. The first minute over its
  limit needs enough of the higher load in it, and one that has too little is followed by another.
- At a CPU that requests share, a slow request also meets those that come after it. It was given the time of the crowd that an average
  request meets, so the slowest answers in the first minutes of a steep spike were too fast. It also stays at its instance: a crowd there gets
  no smaller when others join.
- An instance that joined in the second in which the period of a metric ended made its average too low, which could put off the next
  instances by minutes.

## [1.0.2] - 2026-12-28

Reads CloudFormation, CDK, Azure Resource Manager, Bicep and Kubernetes. Keeps every scan like a commit,
with branches, comparisons and an agent that works like git. Plays loads over time close to what a
simulation of every request gives, and brings the result to pull requests and alerts.

### Added

- Scaling through time follows everything a group has. Several rules at once, each with its own metric, period
  and delay: the one that asks for most adds, and instances go only when none needs them. How fast a group may
  change, as the `behavior` of a HorizontalPodAutoscaler says it, worked out as its controller does. Bounds
  that change by the clock in their own time zone. Warm pools, predictive scaling, spot instances that are
  taken away (`interrupt` in an event), and groups that go to zero, whose messages wait and whose requests
  wait or fail. The cost follows the instances paid for. In a definition: `rules`, `schedule`, `warm_pool`,
  `behavior` and `spot` under `scaling`. See [Scaling](https://morpheuslord.github.io/stackweight/definitions/#scaling).
- Long steps are played in parts while a group moves, so a week or a step of half an hour gives the count, the
  times and the cost of short steps.
- An Auto Scaling group or ECS service that loses a zone starts others in the zones that are left, and the
  result shows it.
- More metrics to scale on: response time (average, 95% or 99%), places taken, requests waiting, messages
  with those being worked on, the age of the oldest message, connections, network and disk.
- Scaling can be seen. Every map shows what can scale with its count, its bounds and what changes it. Played over
  time, instances that are wanted, starting, ready and leaving look different, and so does a group at its most.
  Each change has its moment, its reason and what it does to the cost. The same signs are in the resource
  map, the load flow, the table, deployments, branches, environments and comparisons.
- `stackweight load` lists what scales, and when it grew and shrank, why and at what cost. JSON has the same under
  `scaling` and `timeline.scaling`. A comparison, and so the comment on a pull request, says when a change
  alters how something scales and what that can add at the peak.
- The load at the peak counts the instances that scaling has by then, in the maps, the table, the inspector, the
  sweep, `stackweight load` and `stackweight evaluate`, and so do the response times. A group whose scaling
  carries the peak is no longer shown at 210%. How many it has then, and what the number it starts with would
  give, stand beside the figure. The first bottleneck is the one that is full first with all that scaling adds.
- Machines that a capacity provider starts for tasks, the environments a function keeps ready, Jobs for messages,
  app plans, Cosmos DB throughput and services bought in units show how they scale like everything else does,
  and so does a folded network or zone, as the sum of what is inside.
- `starts` and `timezone` in `load_profile`: the day, date and time zone a load begins at.
- Every AWS service that scales by itself is followed or named. Followed under a played load, with the cost of
  each hour: Lambda's provisioned concurrency with its schedules, its own price for run time and the requests
  that find none free; the maximum concurrency and the event pollers of a queue's reader; readers of Aurora and
  Neptune; DocumentDB and Neptune Serverless; shards of ElastiCache; SageMaker endpoints; Spot Fleets; Elastic
  Beanstalk; App Runner; Keyspaces; Kinesis streams on demand; and the machines that an ECS capacity provider
  adds for tasks. RDS storage and MSK broker volumes cost the size they grow to for what is stored. What a
  definition can't describe, such as EMR or Glue, is a gap with the reason and the bounds in the code. See
  [Autoscaling](https://morpheuslord.github.io/stackweight/reference/load-model/#autoscaling).
- Containers of Cosmos DB that share the throughput of their database draw on it together, and its autoscale is
  paid by the hour. Units of SignalR and Web PubSub follow the clients that are connected, and the replicas of
  a vector search index on Vertex AI their CPU.
- Disks that grow by themselves on Azure and Google Cloud cost the size they grow to for `stored_bytes`: PostgreSQL
  and MySQL flexible servers and Cloud SQL, by the steps each provider documents.
- Ansible: `azure_rm_mysqlflexibleserver`, `azure_rm_aks`, `azure_rm_aksagentpool`, `azure_rm_containerapp`,
  `azure_rm_appgateway`, `dynamodb_table`, `ecs_cluster`, `ecs_service`, `ecs_taskdefinition`,
  `application_autoscaling_policy`, `lambda_event`, and Google Cloud's Cloud Run services, worker pools and
  deployed vector indexes. They scale as the same stack does in Terraform.
- Findings about scaling: requests that come while a group is at zero, a metric that doesn't show that the
  group is full, and rules that keep adding and removing instances. A maximum that is too low is found for
  every metric, and by the hour where it changes.
- Autoscaling is read in full from every format: every policy, metric and alarm of an Auto Scaling
  group and of Application Auto Scaling, schedules, warm pools, predictive scaling and spot shares;
  every signal, schedule and scale-in control of a managed instance group; every rule and profile of
  an Azure autoscale setting, and the scale rules of Container Apps; every metric and the `behavior`
  of a HorizontalPodAutoscaler, KEDA's triggers, its HTTP add-on, cron hours and way to zero. What
  can't be followed is named with its resource and reason, and no other rule takes its place. See
  [the load model](https://morpheuslord.github.io/stackweight/reference/load-model/#autoscaling).
- Scaling of Azure's and Google Cloud's managed services is played with the load, and the cost follows:
  App Service plans with the apps on them, automatic scaling, Elastic Premium, Consumption and Flex
  Consumption functions, serverless Azure SQL with its pause, Cosmos DB autoscale by the hour, Event Hubs
  auto-inflate, Service Bus Premium, API Management, Application Gateway v2 by its capacity units, and
  predictive autoscale; Spanner, Bigtable, read pools of Cloud SQL and AlloyDB, both generations of Cloud Run
  and of functions, worker pools and App Engine. What can't be followed is named with its reason. See [the
  load model](https://morpheuslord.github.io/stackweight/reference/load-model/#autoscaling).
- `use` as a metric to scale on: the fullest limit of a service bought in units, in percent.
- KEDA's triggers have the figures KEDA itself takes where the code gives none, and count the messages that
  consumers have taken where KEDA does (`scaleOnInFlight`, `queueLengthStrategy`, `lagStrategy`,
  `excludeUnacknowledged`). Also read: `useCachedMetrics`, `paused-scale-in` and `paused-scale-out`, the range of
  a Prometheus query, and the HTTP add-on's `InterceptorRoute`.
- Knative Services scale as their autoscaler does it: by requests at once or a second, over a minute or in a
  burst over six seconds, down to none, with the settings of the service and of `config-autoscaler`.
- KEDA's `ScaledJob` starts a Job for so many messages at every look, with each of its strategies. The pods and
  the messages that wait follow from how long the work takes.
- Nodes of a cluster go as their autoscaler lets them: under half full for ten minutes and none right after some
  were added, by the `auto_scaler_profile` of AKS or the command line of a cluster autoscaler; under Karpenter by
  `consolidateAfter`, the policy and the budgets. Pause pods with a low priority give their place to others, a
  ResourceQuota caps an autoscaler, the pods of a StatefulSet start one after the other, and a pod serves no sooner
  than its probes ask. What keeps a node (a PodDisruptionBudget, `safe-to-evict`) and what the cloud decides itself
  (node auto-provisioning, OpenShift's MachineAutoscaler) is named.
- Ansible: `autoscaling_group`, `ec2_launch_template`, `autoscaling_policy`,
  `autoscaling_scheduled_action`, `cloudwatch_metric_alarm`, `azure_rm_virtualmachinescaleset`,
  `azure_rm_autoscale` and Google Cloud's instance template, group manager and autoscaler make
  resources with a price.
- Ansible: regional instance groups and autoscalers of Google Cloud, scale-in controls and forecasts of its
  autoscalers, alarms on several metrics, the end of a scheduled action, and the defaults and dimensions of a
  rule in `azure_rm_autoscale`. `disable_scalein` of `autoscaling_policy` is read under its own name.
- Environments. `--env prod` on every command that reads code picks the values of one environment in all
  formats at once: `.tfvars` files, Terraform workspaces, Helm values, overlays, parameter files and
  parameters with allowed values, sections of `samconfig.toml`, CDK stages and Ansible inventories. A project
  remembers it, and each deployment can have its own. `stackweight compare --env-a staging --env-b prod`
  compares two environments of the same code. The upload form lists them, and a scan can be read again for
  another one. See [Production, staging and the
  rest](https://morpheuslord.github.io/stackweight/getting-started/environments/).
- Value files that are not in use are named, with what they would change about the number of instances and
  about scaling. A finding that says "Nothing adds instances" names the file that would.
- `--values` and `-f` are other names for `--var-file`.
- Requests by url. An action can say `url: GET /api/cart` in place of naming its servers, and the rules
  in the code say who answers: load balancers, API routes, CDN behaviours, URL maps, Application Gateway,
  Front Door, weighted and failover records, Ingress, Gateway API, Istio and canary releases. Each group
  gets its share and has its own queues, scaling and cost; the response time is that of the mix. Mirrored
  requests load their group, and a group that fails gives its share away only where the platform does
  that. The Requests view and the load flow show the rule and the share. See [Requests by
  url](https://morpheuslord.github.io/stackweight/definitions/#requests-by-url).
- A relation's `then` without a `split`, and an action with several groups in `at`, are divided by the
  weights of the balancer before them instead of evenly.
- How a load balancer, a Kubernetes Service, an ingress or a mesh hands out requests is read from the code
  and played: in turn, to the instance with the fewest requests, to the better of two, at random or by a
  hash. Zones without cross-zone balancing, clients that stay with an instance, slow start, health checks
  and draining count too, so the result shows the busiest instance and not only the average one.
  `Evaluation.load.balancing` and `stackweight load` name it. `runtime.balancing` says what the code can't,
  and an event with `zone` takes away the instances of a zone. Response times behind a load balancer are
  shorter than before, because requests in turn queue less than requests at random. See
  [How requests are handed out](https://morpheuslord.github.io/stackweight/reference/load-model/#how-requests-are-handed-out).
- `runtime.batch`: workers that take several messages from a queue at once and work on them one after
  the other, finished one by one or all together. A message then waits behind the others of its batch,
  which the load model counts. The batch size of a Lambda event source mapping is read from the code.
- Alerts for a project: the price goes up by an amount or a percentage, passes a budget, the system
  holds too few users, another part breaks first, prices are old, or a scan failed. Sent by mail, to
  Slack and to signed webhooks, once for each cause and once when it is over, with tries again, a log
  and a test button. See [Alerts](https://morpheuslord.github.io/stackweight/getting-started/alerts/).
  The API process sends them (`ALERTS_POLL_SECONDS`).
- `stackweight scan --comment` writes what a change costs, why, and what it holds as one comment on
  the pull or merge request a GitHub or GitLab build is for, and updates it with every build. Only
  the build's own token is used. See [Comment on pull
  requests](https://morpheuslord.github.io/stackweight/getting-started/pull-requests/).
- Two test matrices for load, 140 named combinations: twelve ways load changes over time at six levels,
  and 68 shapes of systems on every platform. Each is compared with a simulation of every request, with
  arithmetic or with a rule that must hold. A quick part runs with every build, all of it weekly and
  before a release (`tools/realism/matrix.py` prints the table).
- A test matrix of sixty stacks that scale and share their load, written in every format with the value
  files of their environments. Each is compared with a simulation of every request, in which every
  autoscaler is written from its platform's documentation or source.
- `tools/realism/balancers.py` measures HAProxy and NGINX in front of small servers: how they hand out
  requests, and what happens while a server joins, leaves, warms up or dies.
- Response times come with a range where something is more than 85% busy (`certain`, `mean_low_ms`,
  `mean_high_ms`, `p95_low_ms`, `p95_high_ms`): eight of ten measurements of ten minutes should fall
  in it. `stackweight load` prints it and the Over time page shows it.
- The load model is compared with a simulator for the shapes systems take in real life: caches,
  queues with workers, connection pools, calls side by side, functions, pods with CPU limits, read
  copies, rate limits with retries, rare heavy requests, and four kinds of spikes; and with 20
  published measurements. `tools/realism/simulated.py` repeats it. `tools/realism` measures three
  more real systems, repeats its runs and does not count those that something disturbed.
- Load over time. `stackweight load` plays a day, a week, a spike, a ramp, a launch or your own
  figures (`--csv`) through the stack step by step: autoscaling of Auto Scaling groups, ECS,
  Kubernetes, managed instance groups, scale sets and App Service plans with their metric delays
  and start times, Lambda, Cloud Run and Azure Functions, Aurora Serverless, DynamoDB and
  Cosmos DB capacity, queues, burst credits, connection pools, retries, cold starts, emptied caches and
  events such as a slow failover. It says what breaks first, when, why, which changes would hold
  (each one is played through again), and what the time costs. `--check` fails a pipeline.
  See [Load over time](https://morpheuslord.github.io/stackweight/getting-started/load/#load-over-time).
- Response times. Every evaluation gives each action's average, median, 95th and 99th percentile
  at average and peak load, with the parts they are made of, from queueing theory. Compared with
  a simulator that plays every request, and with a real system.
- Limits. Every evaluation lists how far each limit goes: CPU, memory, disk operations and
  throughput, network, requests at once, connections, connection pools, NAT and App Service
  ports, requests per second and account quotas, and at what multiple of the load it is full.
- Load definitions can say how resources work (`runtime`), how callers behave (`clients`), what is
  good enough (`goals`) and how the load changes (`load_profile`). Steps can have `on_miss`, and
  `disk_io` and `disk_bytes` are new operations. Definitions written for 1.0.1 work unchanged.
- `stackweight evaluate --profile` and `--csv` add the simulation to an evaluation, and
  `load_inputs.load_profile` puts a profile into a scenario.
- Benchmarks for EC2 memory, RDS CPU and MariaDB connections, KMS, Kinesis, Azure and Google Cloud
  virtual machine CPU and memory, and Event Hubs.
- Prices for the resource types people really use. In 97 public repositories, 99% of the AWS
  resources, 97% of the Azure and 98% of the Google Cloud ones now have a price or are known to be
  free, against 74%, 61% and 51% in 1.0.1. What has no public price says so and says what to add.
  See [Catalog coverage](https://morpheuslord.github.io/stackweight/catalog/coverage/).
- Estimates checked against the providers' own arithmetic: 132 worked examples from the AWS, Azure
  and Google Cloud pricing pages within 1%, ten whole stacks and 29 months of changing load worked
  out by hand to the cent, 14 AWS and 10 Azure regions, and 17 amounts of published bills.
- Hours in the month, monthly credits, and a saving percentage for commitments the price lists do
  not hold (AWS Savings Plans, Google Cloud flexible commitments): in the project settings, in the
  API and in `--adjustments` (`month_hours`, `credits_usd`, `discount_pct`).
- How much of a commitment is used (`used_pct`, Used (%) in the project settings). The idle rest of
  a savings plan or reservation is on the bill as well.
- Extended support for old versions of EKS, RDS, Aurora, DocumentDB, ElastiCache, OpenSearch, Azure
  Database for PostgreSQL and Cloud SQL, charged from the day it starts.
- Google Cloud's sustained use discount, committed use rates, GPUs, local SSDs and paid images.
- "Could save" also offers Valkey instead of Redis OSS, gp3 instead of gp2 volumes, and an upgrade
  to a version in standard support, each priced from the same snapshot.
- More always-free allowances: Step Functions, CloudWatch alarms and dashboards, Synthetics, X-Ray,
  Cognito, CodeArtifact, CodePipeline, Cosmos DB's free tier, and for Google Cloud BigQuery,
  Firestore, GKE, Artifact Registry, Cloud Scheduler, Cloud Tasks and Workflows.
- Load balancer rule evaluations are counted from the stack's listener rules.
- A Terraform `google_compute_image` data source gives its family's operating system and licence,
  and the functions `basename` and `dirname` are read.
- CloudFormation templates in YAML and JSON are read like a Terraform stack: parameters,
  parameter files, conditions, mappings, every function, nested stacks, stack sets, exports and
  imports. More than 300 AWS types are mapped, and a type that is not is shown as not priced.
- AWS SAM templates are expanded without running anything: functions, APIs, events, policies,
  aliases, tables, state machines and nested applications.
- CDK apps are read from the `cdk.out` that `cdk synth` writes, with every stage and nested
  stack, and addresses that follow the constructs in the app's code.
- `--var` and `--var-file` take template parameters, and a region that a template leaves open is
  one unknown that is filled in for the whole stack.
- Guides for CloudFormation and SAM and for the CDK in the documentation, with worked examples.
- Azure ARM templates and Bicep files: `stackweight parse`, `estimate`, `evaluate` and `access`,
  uploads and the agent read them without the Azure or Bicep tools. Parameters, variables,
  functions, loops, conditions, nested and linked templates, local modules, `existing` resources
  and all deployment scopes are evaluated; about 300 Azure resource types become the `azurerm`
  types the catalog prices. Values that only Azure can work out stay unknown with a reason.
- `--var-file` takes `.bicepparam` and parameter `.json` files, and `--var` sets ARM and Bicep
  parameters. `location` says where the resource group is.
- An application setting that holds the address of an Azure server, storage account, cache or
  vault of the same template links to it.
- Azure types without a charge of their own, such as web apps on a plan, Front Door routes and
  Service Bus queues, are shown as free instead of not priced.
- Kubernetes manifests: `stackweight parse`, `estimate` and `evaluate` read YAML and JSON
  objects, fill in LimitRange defaults, and link Services to pods, Ingresses to Services and
  applications to the Services and databases their settings name. Values of Secrets are never
  kept.
- Pods are packed onto the nodes of their cluster by what they ask for, with each service's
  published reservations and limits, DaemonSets, node selectors, taints, spread rules
  and autoscalers. The estimate shows how full each node pool is and each workload's share of
  its cost. Nodes are counted once.
- Each cluster is shown with the service that runs it: Amazon EKS, Azure AKS, Google GKE, or
  self-managed. Every one has its own control plane fee, node reservations, pod limits, load
  balancers and disks. The service comes from the cluster in the stack, from `--cluster
  service=`, or from what the manifests give away, with the clue shown as an assumption.
- Self-managed clusters: virtual machines whose start script runs kubeadm, k3s, RKE2 or MicroK8s
  are read as a cluster, and `--cluster` describes one on any cloud or on your own hardware
  (`cloud=own` with the size and monthly cost of a machine).
- AKS virtual nodes are priced one pod at a time, and AKS Automatic adds its fee for each vCPU.
- Load balancers and disks that a cluster creates for Services, Ingresses, Gateways and volume
  claims are priced. Pods on EKS Fargate and GKE Autopilot are priced one by one.
- Kustomize overlays: bases, components, patches, names, labels, images, replicas, generators
  and replacements are built without running `kustomize`. Each overlay is a deployment of its
  own. A base at a web address is named in a warning and never fetched.
- `stackweight estimate overlays/production` reads one overlay with the bases it names, wherever
  they are on your computer, as `kubectl apply -k` does. `estimate` and `evaluate` say which
  bases, charts and files were left out.
- Helm charts are rendered in plain Python, with values files (`--var-file`), single settings
  (`--var image.tag=1.2`) and the subcharts in `charts/`. No chart code is run and nothing is
  downloaded: a dependency that is not there is shown as unknown. A template that cannot be
  evaluated is named with its line, and the rest is still read.
- `--cluster` says what manifests run on when the stack has no cluster, for the whole stack or
  for one directory. Without it the nodes are unknown, with a setting to fill in, and never $0.
  With clusters on several clouds, objects made for one cloud go to that cloud's cluster.
- Node pools that Karpenter runs, and EKS Auto Mode: the machine type is picked from the price
  list as the one that carries the pods for the least money, within the NodePool's requirements
  and limits. It is shown as an assumption. The fee of EKS Auto Mode is added for each node.
- Load on a cluster: autoscalers start pods as the load grows, and pods start nodes. The
  bottlenecks show which limit is met first: the CPU or memory limit of the pods, the
  autoscaler's most replicas or a namespace's quota (`pods`), the most nodes of a pool
  (`nodes`) or the cores of the nodes that run. The sweep shows the same limits and the cost.
- Load over time on a cluster: the workloads share the nodes, a pod without room waits for a new
  node, and nodes come and go with the pods. `stackweight load` says when a node pool is too
  small, which change holds, and what the day costs.
- A load definition can send requests to an Ingress, a Gateway or a Service by its own name.
  The load goes to its load balancer, or to the workloads the Service selects.
- The workspace's charts have a "Nodes and pods" tab: how full each node pool is, each
  workload's pods and its share of the cost, and pods that find no node.
- Objects declared through Terraform's Kubernetes provider are read the same way.
- Addresses such as `shop-db.c9akciq32.ap-south-1.rds.amazonaws.com` in an application's
  settings link it to the database, cache or bucket in the stack that has that name.
- The history of a project in the web app. Scans sit on branches, like commits: a line of prices
  over all of them, what moved the price on every row, tags, a mark for what is live, and an
  earlier scan brought back as a new one. Compare any two scans, branches or tags by price,
  resources, diagram, code and load, start and merge branches, and look at one resource through all
  scans. See [See what changed between scans](https://morpheuslord.github.io/stackweight/getting-started/history/).
- Deployments in the web app: every part of a system with its framework, cloud and price, test and
  staging copies with a total of their own, and what two of them share, counted once.
- Request flow in the web app: one action followed through every deployment and cloud, with sliders
  that try other numbers.
- Load versions in the web app, with what each one did to the price, and an answer to "was it the
  code or the load?".
- The comparison shows how much goes from one part to another at the peak, as thicker lines on the
  load map, and the load through the day against each limit when the definition has a `time_profile`.
  A resource's past also lists the price pulls and load versions that moved it.
- Over time, a new view of a scan: choose a day, a week, a spike, a ramp or a launch and see what
  breaks, when, why, what helps and what it costs.
- A page to let a terminal in with a short code (`/activate`), and a list of the terminals that can
  get in as you on the account page.
- Scans are versions of a project, as in git. Each has a message, a short id, an author and the scan
  it follows. The API has the history with what moved the price in between (a price pull, a load
  definition, an upgrade), branches, merges with conflicts settled per deployment, tags with a `live`
  mark, and earlier versions brought back as new ones. Scans of older releases become the line `main`.
- Comparisons of any two versions: every cause of a price difference in steps that add up to the last
  digit, the changed lines with what each one costs, both sides on one diagram, and the life of one
  resource. They are worked out by the worker once and kept.
- Deployments over the API: what each part of a system costs and uses of the others, which one owns
  what several declare, data between clouds, and test copies with a total of their own.
- `GET /scans/{scan_id}/flow` follows one action through every deployment and cloud.
- Load definitions have messages, and the API shows what changed between two versions, which scans
  used them and what they did to the price and to the users held.
- Pushes in format 2 carry a whole system, its load definition, a message and the branch at once,
  are refused when somebody else was faster, and can be sent again safely. Code can come along only
  when a maintainer turned that on (`accept_agent_code`).
- Signing in from a machine with a short code gives it a personal key that works on every project the
  person may use, within its scopes. New key scope and permission `history.write`.
- `CHANGES_PER_HOUR` limits new comparisons per caller.
- Several deployments as one system. Stackweight reads the base, every other deployment beside it and
  their test copies in one go, whatever each is written in and whichever cloud it is on. It finds
  what one uses of another (Terraform state, data sources, names, ARNs, host names), counts what two
  of them declare once, and shows the live total, then the total of each copy. `--with` adds a
  deployment kept somewhere else, `--copy` marks a copy. See
  [Several deployments](https://morpheuslord.github.io/stackweight/getting-started/deployments/).
- `stackweight compare` shows what changed between two versions, what each cause costs and what the
  system holds afterwards. The causes add up to the difference exactly, also across a rename or a
  move to another framework. As a table, JSON, or a comment for a pull request. See
  [Compare two versions](https://morpheuslord.github.io/stackweight/getting-started/compare/).
- Follow a request through every deployment and cloud: `stackweight load --follow ACTION` lists each
  hop with its load, cost and time, and whether the user waits for it. An action in a load definition
  can hand work to others with `then`, and Stackweight reads from the code what a queue, a bucket, a
  topic or a schedule starts. See
  [Follow a request](https://morpheuslord.github.io/stackweight/getting-started/request-flow/).
- Calls between regions and between clouds take the way there and back into account, from Microsoft's
  published round trips or, marked as assumed, from the distance.
- Commands that work like git, on your machine alone or with a server. `stackweight scan` reads the base and every
  other deployment in one go, whatever framework and cloud each is on, and shows what changed, what it costs and how many
  users it holds. `push` records them together or not at all. `status`, `log`, `diff`, `show`, `blame`, `branch`,
  `switch`, `merge`, `tag`, `undo`, `restore`, `live`, `init`, `clone`, `fetch`, `pull`, `remote` and `config` do what
  their names say, and `completion` completes them at the press of Tab. A deployment that changes its framework goes on
  a branch first. Offline work is sent later, in order.
  See [Scan from your terminal](https://morpheuslord.github.io/stackweight/getting-started/agent/).
- The server works out a push before it is saved (`POST /projects/{project_id}/scans/preview`) and gives a scan's content
  back (`GET /scans/{scan_id}/content`). Code is in neither.
- `stackweight define` asks what the code can't tell, such as how many users there are or what a cluster is
  made of, and writes the load file. It asks only about what is new and leaves the rest of the file as it is.
  See [Fill in what the code can't tell](https://morpheuslord.github.io/stackweight/getting-started/define/).
- `--region` for `parse`, `estimate`, `evaluate`, `load` and `compare` says the region that the code leaves
  open, as in `provider "aws" {}`. `load` and `compare` take `--cluster`, `parse` and `compare` take
  `--with`, and `compare --with-after` names what only the later version has.
- The Terraform functions `startswith`, `endswith`, `strcontains`, `sensitive` and `nonsensitive` are read.
  What `sensitive` marks is never kept.
- A value that nothing takes is named: a `--var` that no variable or parameter has, a usage figure that no
  charge reads (with the key that was meant), and a `--cluster` for a folder without Kubernetes objects.
- `stackweight benchmarks import` reads the results of pgbench, sysbench, k6 and JMeter into a file for
  `--benchmarks`. What you measured there goes before the shipped library, as in a project on a server, so no
  copy of the library is needed, and `benchmarks validate --dir` accepts it.
- `stackweight login`, `logout` and `whoami`: sign in to one or more servers in the browser, with a short
  code from a machine without one, or with a key. Keys stay in the operating system's keyring.
  See [Sign in from a terminal](https://morpheuslord.github.io/stackweight/getting-started/sign-in/).
- `stackweight project` shows and changes a project's name, deployments and load versions from the terminal.
- `--fail-if` ends a build with exit code 5 when a change passes a limit, such as `cost>+10%`, `cost>2500` or
  `users<1000`. `stackweight compare`, `scan` and `push` have it. `scan --ci` and `push --ci` never ask and
  print JSON, and `--markdown FILE` writes a comment for the pull request.
- The Requests view and the request flow say how long answers take at the peak, with the range
  where something is more than 85% busy. So do the slowest answers over time.
- A saved scenario can be renamed, on the scan's page.
- `stackweight login --allow-changes` asks the person in the browser whether this terminal may
  change projects too. With their yes `stackweight live`, `project rename` and `project
  deployment` work on the server, as far as their role goes. It is listed and taken back on the
  Access page and named in the audit log.
- Benchmarks in the docs: how the costs and the load results are tested, what came out before and after the work on
  this release, with charts, all 406 named combinations with their result, and where the results are still off.

### Changed

- **Needs action when you upgrade:** both deployments run PostgreSQL 19 in place of 16, which cannot open
  the old files. The new version stops with a message until you start it once with the profile
  `postgres-upgrade` (`COMPOSE_PROFILES=postgres-upgrade` in Komodo). That makes a backup, loads it into
  a new database next to the old one and checks that every row arrived. The old data is only read, so you
  can go back to 1.0.1. The steps are in
  [Backups and upgrades](https://morpheuslord.github.io/stackweight/deploy/backups-and-upgrades/#from-postgresql-16-to-19).
- A stack whose load is played over time is evaluated many times faster. A change that is tried on what
  breaks is only played for the part of the stack it is in, and the same change never twice. A platform
  of 200 parts with 20 groups that scale took minutes and now takes seconds, with the same results.
- The README and the first page of the documentation start with what a stack does under load, with a
  quick start that works offline and pictures of the new screens.
- Every guide was followed again, command by command and screen by screen. New in the guides: a first
  load definition for your own stack, measuring the times it needs, complete GitHub Actions and GitLab
  CI files, which prices to fetch, a how-to for every screen, restoring a backup and single sign-on.
- Response times and limits are closer to what a system does, so figures differ from earlier builds:
  - a CPU that requests share gives the right median and percentiles for uneven work;
  - queues in a row pass uneven traffic on, and a database shared by several instances, or by other
    groups, slows each of them by what the others really take;
  - pods with a CPU limit and ECS tasks run at full speed until the limit's 100 ms slice is used up,
    so they are quicker at low load. This takes requests that run in parallel for granted: set
    `order: in_order` for a program with one event loop;
  - "requests at once" and connection pools are full at the load where their places run out with
    the queues there are, not at rest;
  - functions near a small concurrency limit are refused by chance before the average reaches it;
  - workers of a queue serve one line together, and the wait of a message counts the workers that
    are added before its turn.
  - a group that scales adds and removes instances when the platform does: a reading counts the instances it is
    of, an alarm that stays on acts every minute, rules of Azure average their window, pods that start count as
    idle for an HPA, and what is paid ends at the second an instance goes;
  - a group with few places per instance and uneven work waits as long as its requests played one by one;
  - clients that stay with an instance for a short time no longer make a group read as over capacity that only
    has a busy instance now and then.
- Everything is faster, with the same results to the last digit. An evaluation of 500 resources
  takes less than half the time, one with a load sweep a quarter, and 5,000 resources with a sweep
  take about two seconds. A full AWS price snapshot of a region needs a quarter of the memory, and
  `stackweight --help` starts five times faster. See
  [Performance](https://morpheuslord.github.io/stackweight/reference/performance/) for the
  figures and what makes a scan slow.
- The scan list and the project list no longer open every stored estimate: with 3,000 scans they
  answer in a fraction of a second instead of 10 to 17. Migration 0009 keeps the figures they show
  beside each evaluation. It rewrites the evaluations table once, about a second for each 1,000.
- Searching the price library for a word is twice as fast, so a search through all EC2 prices of a
  region no longer runs into its time limit on a server that is not busy.
- **Bottleneck lists can change for the same stack.** The new benchmarks give a capacity to
  resources that were listed as not assessable before, so a database's or a virtual machine's CPU
  can now be the first bottleneck. Costs don't change.
- The evaluation's JSON has the new fields `load.latency`, `load.limits` and `timeline` (`null`
  without a load profile).
- The parsed stack format is 1.1: it names every format found in a stack in `frameworks`, and
  `stack_kind` can be any format Stackweight reads. Documents in format 1.0 are still accepted.
- **Estimates can change for the same stack.** Checking against the providers' pages found wrong
  prices, listed under Fixed. T3 and T4g instances without a CPU figure are now priced with no
  surplus CPU credits, shown as an assumption, instead of staying unpriced.
- Catalog files write hourly quantities with `month_hours`, can compare dates with `priced_on`, share
  lookup tables (`tables.yaml`), copy attributes between resources (`links.yaml`) and match an AWS
  usage type by its exact name (`_name`). See
  [Catalog format](https://morpheuslord.github.io/stackweight/reference/catalog/).
- An estimate in which nothing could be priced says that its total is not known, not 0.00.
- Load definitions with hundreds of actions are routed faster on large stacks.
- The project's Scans tab is called History, and comparing two scans has a page of its own. Old
  links still work. On a phone every project page now fits the screen.

### Fixed

- A Bicep file that ends in the word `resource` gets a warning; it ended the scan.
- CloudFormation: a template with a location of some thousand characters that names no template kept a scan
  busy for half a minute and longer. It is read at once.
- What a suggested change adds to the bill held a rounding difference of all the other groups, up to a few
  dollars in a stack of 20 groups, and was not known where one of these had no price. It is the cost of
  the change alone now.
- Editing a scenario of a large stack kept the evaluation processes busy with every edit that was typed
  over, and everybody else waited. Those are no longer begun, and one person never gets all processes.
- Istio, and Google's balancers with `LEAST_REQUEST`, draw each of the two instances they compare from all
  of them, so both can be the same one. With two or three instances response times were shown a tenth too
  low. `two_draws` says it in a definition.
- Instances with weights of their own (`balancing.weights`) were taken to get their requests at random also
  where the balancer goes round. They get them in turn: with weights 2, 1 and 1 the first gets every second
  request. At 60% load response times were a quarter too high, the 95th percentile almost half. The same
  holds for an instance whose share still grows (`slow_start`), and an instance name with a `/` in it no
  longer counts as one that has just joined.
- Containers with a CPU limit behind a balancer that goes round or looks for the fewest requests were shown
  up to a third too slow with short requests, and up to a fifth too fast with requests longer than the CPU
  time of a period, which no balancer can keep from standing still. Between two worked-out loads close to
  the limit response times were up to 6% too high.
- With zones that keep to themselves, instances of several weights or clients that stay, one kind of
  instances got its requests as evenly as another kind finishes them. A single instance in a zone behind
  a balancer that takes turns showed a queue a fifth too short.
- Where few clients are given to instances by a key or keep their connections, the busiest instance has
  more of them than was shown (a third more than its share in place of 30% with 90 clients on 6 pods), and
  the range of a response time also covers another draw of the clients.
- A simulated day of a group whose zones are uneven is worked out a fifth faster.
- A program with one event loop (`order: in_order`) in a container with a CPU limit was taken to be as slow as
  the limit all the time: with 0.3 CPUs a request of 10 ms waited as if each took 33 ms. It runs at full speed
  until the CPU time of the period is used up, as Linux does it, and the average and the percentiles follow.
  Below half load its average was up to 1.5 times too high and its 95th percentile up to 1.8 times.
- A Lambda function with provisioned concurrency got the free million requests and the free run time on demand.
  AWS gives such functions no free tier, so it is left to the other functions.
- The queue rule of a Container App counted only the messages that wait. It counts those in work too, as KEDA does
  unless `queueLengthStrategy` says otherwise. Custom rules of the types `http` and `tcp` are read.
- A SageMaker endpoint in CloudFormation that names its configuration with `!GetAtt` lost its instances, the size
  of an Azure scale set with flexible orchestration was not read, and a GKE node pool in Ansible with
  `autoscaling: {enabled: false}` was scaled all the same.
- A PostgreSQL flexible server from Ansible had no price for its machine, and none for its standby.
- Scaling modules of Ansible are read by the names in their collections, and a Google group manager that names
  its template directly has the price of its machines.
- A full limit on memory, connections or ports refused nearly every request in one step of a simulation and let
  all of them in during the next. It lets in as many as end now, and who finds no memory never queues for the
  CPU. The slow part behind such a limit is named first, with all that it is asked for.
- Pods are spread over the zones within the skew that the code allows, whatever the order of the nodes.
- A web app on Azure had no link to its App Service plan in a played load: it ran on one instance whatever
  the plan had, and nothing scaled it. It runs on the plan's instances now.
- Functions on a dedicated App Service plan scaled as on a Consumption plan. Function apps with Linux went to
  200 instances, not 100, and those on Flex Consumption had neither their limit nor their size.
- Cloud Run ignored the bounds set on the service, manual scaling and the targets for CPU and concurrency,
  took 80 requests at once with less than one CPU, and services of the first version didn't scale at all.
- An autoscaled Spanner instance was priced as one node whatever its least size, and a Cloud SQL read pool as
  one node whatever their number.
- Workers of a queue that an event took away (`capacity: 0`) went on working in the simulation. Their
  messages wait now.
- A group that scales on a metric without a figure, such as memory that no request says it uses, shrank to its
  minimum in the simulation. It keeps its instances now, and the result names the rule.
- Pods that found no room on the nodes kept a HorizontalPodAutoscaler from ever removing any, so a workload
  that once asked for more than fits stayed large, with its nodes and their cost. They go first now.
- An Auto Scaling group with a mix of on-demand and spot instances was priced as if all of it ran on demand.
  Only its on-demand share has a price now, and the spot share is named as a part without one.
- An upload keeps inventories without an ending under `inventories/` and `environments/`, which it left out.
- A load definition or scenario that names a driver the saved load definition does not have, as the
  Definitions page sends right after "Add driver", stopped the evaluations of everybody for a moment
  and answered that the engine had stopped. Such drivers are now left out and named in the notes, and
  an error in one evaluation never reaches the others.
- When an organisation starts to require two-step sign-in, people who are signed in without it are led
  to the page where they set it up. They saw "Could not load" on every page before.
- Files that start with a byte order mark, as some Windows editors save them, are read. Terraform files
  with one were skipped, and some Kubernetes and Ansible files as well.
- `stackweight remote` and `clone` reach a server the way it was reached when signing in, with the same
  `--ca-bundle`. `stackweight pull` says to get the newest code with git before the next push, which would
  take somebody's change back otherwise.
- On a phone, the project list, the members, the benchmarks and the price library no longer scroll
  sideways.
- The same alert can't be added twice, which sent every message twice.
- After too many tries, the message says in how many minutes to try again.
- When a value can't be evaluated in the workspace, or the server is away for a moment, the last result and
  the sliders stay, so that the value can be put right. The whole page went before.
- A YAML file with a date that does not exist, such as `2026-13-45`, a number or `true` that is none, or
  an escape for no character stopped the scan with an error. The file is now named with the line and
  the rest is read; a load definition gets the same message. Such escapes in Terraform, Azure and JSON
  files stopped it as well, and are now read as U+FFFD, as Terraform does.
- A playbook that is not valid YAML is reported, where it was left out without a word.
- A map with numbers as names in Ansible variables, such as `ports: {80: http}`, ended a scan with an
  error, and a template that reads `ports[80]` now finds the port. A value of the wrong kind in a
  Kubernetes file, a kustomization or a role, such as `accessModes: 1.5`, no longer ends a scan.
- A total names everything it leaves out: a module, nested template, role or task file that is not
  there, a file that cannot be read, a provider or type this version does not know. Each is in the
  text, in `coverage.left_out` of the JSON and the API, in the web app, in `scan`, `push` and
  `compare`, and counts against the coverage, which no longer says 100% for them.
- An `--extra-var` that no playbook reads gives a warning.
- The cost of a load over time is left out when nothing that costs money has a price. It read "0.00 USD".
- A comparison names every resource and service without a price: the headline reads "cost not known",
  and a total that others moved says what it does not count. A new bucket without a price file read as
  "No change in cost".
- Servers written one by one are one group in a comparison and in the findings of a load, under the
  name of all of them. A comparison said that a limit was new, or that another part breaks first, when
  one server came or went.
- The changes that a load over time offers are the ones it needs: each is left out in turn and played
  again. The findings name the part that fills the others up, not the ones that wait for it.
- `compare` says once, and only when neither version reads it, that `--region` or a `--var` is not
  used.
- `prices fetch --region` stops at a name that is no region and offers the one that is nearest. It
  wrote a file without prices. A region that has no prices of its own gives a warning.
- A comparison on the server names its load "baseline", as the command line does.
- The project's settings say that another currency is set in the organisation's settings. They said that
  the server had none.
- Messages count properly ("1 resource"), name a file once, and a subnet that the code does not say is
  told as that. An alert that is over reads "No longer: ..." or "This has ended: ...".
- A service that an event slows down, or that has no CPU credits left, slows down what waits for it
  through a connection pool or with limited workers. Before, these answered as fast as ever until the
  service was full. Nodes and machines that containers wait for join on time, not a step late.
- When instances join a group with a backlog, the queues of the old and the new ones are followed apart.
  Before, they were taken as one that could hold more than its limit, so for a moment too many requests
  failed and answers took longer than a full queue allows.
- Autoscalers that follow the CPU of a few instances add one by chance, as real ones do when a short
  reading passes the target although the average doesn't.
- Autoscaling over time follows its own clock and no longer that of the simulation's steps: readings come
  every `period`, are used the moment they arrive, and instances serve from the step closest to when they
  are ready. Before, a group grew up to two steps late and pods were read every 20 s instead of 15. The
  length of a queue leaves out the messages that are being worked on, an instance that came late in a
  period counts for the part it was there, and a pod that waited for a node starts when it has one.
- `tools/realism` reads what one request costs without the queues of the run that measures it, and lets
  only the work that varies vary. Its predictions for a single API server were 8 to 12% too long, of
  which 4 to 5% are left.
- The Over time table and the steady response times give the same 95th percentile for containers with a CPU
  limit and for lines behind heavy requests. Over time worked with the average and the variance alone.
- The range near the limit holds for requests that take long. Ten minutes that see a hundred requests see one
  queue and not a hundred independent ones, and it is mostly shorter than the average. A queue that
  has grown by chance stays uncertain while it shrinks, and long requests take their time to settle
  below 90% load too. For a week with 11 s of CPU time a request the range held 67% of ten-minute
  measurements, now 78 to 81%.
- Percentiles of containers with a CPU limit follow what the limit does: most requests are not stopped,
  a few stand still for several periods, and long requests are stopped more often than short ones.
  Medians were up to 60% too high and the slowest 1% up to a quarter too fast. The average delay
  counts work that is still running when a period ends, and the CPUs of the machine.
- Quick requests in a line for several CPUs (`order: in_order`) no longer wait as if every rare heavy
  request held all of them. With one request in a hundred that takes fifty times as long, on four CPUs
  at 60%, the wait was 70% too long. Medians and high percentiles behind such work follow too.
- Burstable databases (T3, T4g, Aurora too) and EKS nodes pay for the CPU time a load takes above their
  baseline, as machines do. A `db.t4g.medium` that uses one of its two vCPUs is $32.85 a month more
  in Mumbai. The T8i and T9g families are known.
- Losing a zone takes servers away: the others answer at their usual speed and share the work, and what
  is needed is said as a share of what is left. All of them worked at half speed instead. An event on
  one server of a group leaves the others alone.
- A part that is gone (`capacity: 0`) fails the requests that need it, also where its limit is not
  known, such as a database of an unknown size or a queue. Such an event did nothing.
- Servers that are written one by one and share the work of one selector answer as a group made with
  `count` does. Their 95th percentile was 21% too low.
- A region given to a variable in a scenario (`variable_fills`) reaches the resources of a provider block that
  reads it.
- A comparison with a size, class or setting that has no known price says so and is no saving any more:
  the headline reads "cost not known", the step says what left the total, and a `--fail-if` limit on
  the cost is passed. Changing two servers to a type without a price read as $146 saved.
- Differences are written as "302.92 USD more", "0.66 USD less" or "at the same cost", nothing has a sign,
  one resource "differs", and the users a system holds are whole users everywhere.
- What a fix adds to the bill leaves out the traffic, the logs and the requests: more servers share
  them. Four more servers of the photo shop were $6,190 a month instead of $303.
- An action pays for the data, the requests and the work time that it causes. Two actions on one function
  shared everything by their number of calls, so one that sends nothing paid for the other's
  traffic between clouds. `load --follow` also shows work on another machine (`compute` with `to`).
- EKS, AKS and GKE clusters of one name in separate folders keep their own node pools. All of them were
  put on the first cluster.
- Coverage counts a priced resource for the share of its charges that have a price, so a total that
  leaves something out never reads 100%. `coverage.charges_without_price` and
  `coverage.partly_priced` are in the JSON and the API, and the Coverage page says it.
- `estimate`, `evaluate`, `load` and `compare` name a service that no price file holds, with the option that
  fetches it, and print what Terraform, CloudFormation, CDK, ARM and Bicep files leave out, as they
  did for Kubernetes. A CDK app without `cdk.out` ends with exit code 1, not with a total of 0.00.
- `clients.backoff` in a load definition counts: callers wait that long, on average, before they try
  again. It was read and left aside.
- The region filled in for the cluster that Kubernetes files run on counts in the web app and the API
  too. Its nodes stayed without a price.
- `stackweight-server pricing import` and `pricing refresh` have the newest scans worked out again with
  the new prices, as a pull in the web app does. That took a restart of the scheduler.
- Every scan is worked out with the load version, prices, discounts and settings of the moment it was
  made, also when many arrive before the first is read. Several scans pushed at once all took the
  newest load definition. What changed while the newest scan waited follows as an event.
- Comparing two scans looks at each with the discounts, commitments and settings of its time, and names
  a new discount as what moved the price. It said that a price was known for the first time.
- `GET /scans/{id}/copies` puts the load of the live system on a test copy, as the command line does.
  The copy had neither its traffic in the total nor the users it holds.
- A load definition with hundreds of actions, as imported traffic gives, is worked out in a time
  that grows with their number, not with its square.
- Bringing back an earlier scan on the server brings its load back too, as `stackweight restore`
  does. The old code was worked out with the present load.
- A comparison knows a group of like servers under another name, or in another framework, as the
  same servers. It said that they were removed and added. With totals that are the same, reading a
  comparison backwards gives the same steps with the other sign.
- A request that enters at a resource the code no longer has puts no traffic on the others. What
  they send was billed as data to the internet.
- A load definition with a key given twice gets a warning that names the key and the line that
  counts, `value: true` is no number any more, and a rate that no system can get is refused. That
  one ended in figures without end.
- T3 and T4g machines that run hot pay for it in the monthly estimate. The CPU time a load needs
  gives the vCPU hours above the baseline, for servers and Auto Scaling groups. They cost nothing,
  while the same load over time had the charge: a `t3.medium` at 50% is $21.90 a month more.
- A region written by its name gets its prices. `location = "West Europe"` in Terraform or Ansible
  left every price of the resource unknown, and so did `US-CENTRAL1` for a Google Cloud bucket.
- A load definition finds resources by tag wherever the tag is written: Google Cloud labels, the
  `tag` blocks of an Auto Scaling group, `default_tags` and `default_labels` of a Terraform
  provider, and tags and labels in Ansible's Azure and Google Cloud tasks. Such a selector matched
  nothing.
- Ansible playbooks that make an EKS cluster and its node groups (`community.aws.eks_cluster`,
  `community.aws.eks_nodegroup`) are read. The nodes were missing and the pods had no cluster.
- Load over time, close to full: a queue that grows at about 100% load was up to twice as long as
  played request by request, a full queue refused nobody by chance, and the 95th percentile in an
  overload was a third too high. The range is given for a load that is busy all the time too.
- A CPU, disk or link that has lost part of its capacity, or its credits, makes the work itself slower,
  not only the queue. A request that comes while a backlog grows is slowed by those after it.
- A request that waits for another action (`then` with `wait: true`) takes as long as that action takes
  now, with its queues, instead of its time at rest. What the first refuses no longer reaches the
  second, and what the second refuses fails the first.
- `runtime.ready_after` of a node group or node pool says how long its nodes take to start. It was read
  and then not used: every node took the assumed time.
- Over time, the median and the 95th percentile of requests that ask a cache come from hits and misses
  taken apart. One curve for both put half of the medians off by 20% or more.
- Steps that follow a cache miss are taken together. Before, each was a chance of its own, so the median
  of such requests was too high and their 95th percentile too low.
- An emptied cache comes back although its database refuses most queries: of the many queries for a
  popular key one gets through. Before, a database at three times what it can do kept it empty.
- Response times behind a service that refuses requests count those that were answered. Hits of a cache
  before a full database were taken for as slow as the misses.
- An emptied cache fills as fast as the database answers (`cold_cache.popularity` says how unevenly
  its keys are asked for). Only the requests that miss a cache need a database connection.
- Jobs that one event sets off come at the same moment and wait for each other.
- `stackweight evaluate` knows the CPU of an Auto Scaling group from its launch template, measures sizes
  with burst credits against what lasts, uses the sizes under `runtime`, and names the same first
  limit as `stackweight load`. The scale at which a group is full counts the instances it may add.
- `load --check` fails when a goal is missed and, without a load profile, looks at the peak.
- A profile `day` or `week` with its own `peak`, `trough` or `peak_hour` wins over `time_profile`.
- Every table says how many charges have no price although the rest of their resource has one, and
  `stackweight evaluate` lists them, as `estimate` does. It said that everything had a price.
- AWS prices in every region. All 36 regions with a public price list were checked against
  `us-east-1`: load balancers had no price in 14 of the newer regions, Secrets Manager had none in
  Singapore and none for its calls in Ireland, and AppSync connections cost nothing in five
  regions. GPU machines with a paid Linux took the price of a Capacity Block, 97% too low.
  GovCloud no longer gets free allowances it does not have.
- China's regions of AWS and Azure say that their prices are in a list of their own, instead of
  showing an address or a zone at the price of the rest of the world.
- Azure Cache for Redis cost half its price in the Standard and Premium tiers, because one node was
  counted instead of the pair, and Basic caches had no price. Extra replicas are charged.
- `gp3a` volumes are priced by size step, IOPS and throughput.
- Emptying a cache in a load profile raised the use of the database but not its response times or
  the connections held; steps with `on_miss` now run for more requests everywhere.
- CPU work that other actions bring to a group with `concurrency` was left out of its CPU use.
- A service with several copies behind a group with `concurrency` counted as one.
- A limit on requests at once in front of a cache and a busy service, or of a mix of quick and slow
  actions: when every place is held for the slow service, quick requests leave in bursts, and the queue
  outside is longer than it was given. Near 90% load such averages were 30% to 50% too low.
- A database behind a small connection pool and a limit on requests at once: the connections of all
  instances now count, and never more requests wait for the database than there are connections.
  Such systems could look full at 80% of what they carry.
- Azure managed disks were priced as one disk operation (a P10 at 0.91 dollars a month instead of
  19.71), Azure SQL Database general purpose about six times too high, and load balancers, NAT
  gateways, Front Door, DNS, Application Gateway, Cosmos DB, Synapse and PostgreSQL storage with the
  wrong meter or minimum. A meter listed under two names is counted once.
- Google Cloud machines, disks, databases, Bigtable, Cloud NAT and load balancers were looked up under
  names the price list does not have. Instance groups and node pools count every machine.
- WAF web ACLs were free, Valkey caches five times too cheap, EKS extended support 0.50 instead of
  0.60 dollars an hour, and RDS extended support was never charged. Route 53 zones, Aurora I/O, io2
  volumes, SQL Server and Oracle databases, DynamoDB Infrequent Access, Gateway Load Balancers,
  Secrets Manager calls and KMS requests with elliptic curve or large RSA keys used the wrong price.
- MSK Express brokers, provisioned throughput and tiered storage are priced.
- An instance takes its root volume and operating system from its launch template, and an ECS service
  the default capacity providers of its cluster.
- Attributes set to `null`, numbers and flags written as text, and blocks with one unknown argument
  no longer leave a resource without a price.
- An Azure PostgreSQL server inside a subnet is no longer shown as open to the internet.
- Replies of a server that no load balancer stands in front of are priced as data out to the internet.
  They were counted as staying on the server.
- An action whose `runs_on` matches nothing puts no load on anything else. Its reads and writes were
  counted as if they came from outside.
- Functions are recognised in a stack with several roots, so requests to them count as invocations.
- After going back to an earlier load definition, setting or price list, a project and its scans
  show the price they have now. They kept showing the one in between.
- A form that changes one number of a load definition changes only that line of its text. It wrote
  every line with spaces of its own.
- A container that names a queue by its full SQS address is linked to that queue.
- A comparison keeps the load on a resource that was renamed or written in another framework when the load definition
  leaves out the deployment. The total before was too low.
- How many users a system holds is no longer given when a server that does some of the work has no known size, because
  its price is missing. The number was far too high.
- Kubernetes objects in a scan sent by the agent are no longer listed as having no price. Their nodes carry it.
- `--cluster ROOT:...` works when there is only one Kubernetes folder.
- Stored data that grows is billed on its average over the month, as the providers do: half of the
  month's growth, not all of it. Logs follow the same rule until their retention is reached.
- Google Cloud's sustained use discount for a machine that runs all of February, and for groups
  that a load profile makes larger and smaller: the machines added for the busy hours earn only
  what the time they run gives.
- AWS Reserved Instances: their rates were never found in a real price list, because the terms were
  looked up under other names than the list has. A one year reservation of an `m5.large` now takes
  the 38% off that AWS gives. Reservations of Azure Database for PostgreSQL and Azure SQL vCores,
  35% to 60% off, are found as well.
- Detailed monitoring of the machines of an Auto Scaling group, from its launch template or launch
  configuration: seven metrics for each machine.
- The history and the branches count what their totals leave out, on a real server too. They only
  did so in the demo.
- A scan that writes a deployment in another framework no longer lands on `main`: the server
  refuses it and says to start a branch, as the command already did. Merges and steps back made
  without a server still arrive.
- The Definitions page opens in a project without scans, and its preview no longer shows 0 a
  second for an action that isn't saved yet.
- Filling in the cloud, machine type and region of a Kubernetes cluster on the Coverage page
  prices its nodes. The region was put in a place where nothing read it.
- Single sign-on goes back to the sign-in page when the identity provider can't be reached,
  instead of answering 500. The metric `stackweight_price_snapshot_age_seconds` has values now.
- The audit logs' filters for sign-in, mail and organisation events find them, older pages of the
  instance log open, and what a signed-in terminal did carries its person's name.
- History rows for changed settings name who changed them, a load pushed in a build names its key,
  and discounts and credits are called that instead of `adjustment.aws`.
- After editing a scan's files, Compare opens the new scan against the one that was edited.
- `holds` turns red only when a scan held fewer users than its own load asked for, not than
  today's.
- The history's tags for new deployments name them: `+ photos: Terraform on AWS`.
- A comparison's "Still not priced" lists what has no price, and separately what has a part
  without one, the same way the command does.
- The Code tab of a comparison no longer puts what an edit in a variable costs on the next
  resource's line.
- The agent page shows the sessions of the agent guide word for word, and names the files and
  variables the agent really uses. Its columns line up.
- An organisation's display currency shows below the monthly total of the workspace, with its rate
  and day. It was saved and never shown.
- The Division view draws a resource without a capacity figure in grey. It was red, as if it were
  full.
- Columns in terminal sessions and code line up: wider spaces between words, meant for reading
  text, pushed them apart.
- The tables of the Access page can be scrolled with the keyboard on a narrow screen.
- Response times no longer come out as billions of seconds where work with a `variability` below 1 shares an
  instance with something that is hardly used.
- An event that stops a busy group with `concurrency` ends with an answer and no longer with an error, and a
  queue keeps the messages its workers had.
- A Bicep resource that uses itself as its own name stopped the whole read with an error. The name is shown as not
  known, with the reason.
- Traffic of a private server to S3, DynamoDB, SQS, another region and the like left out what the NAT gateway
  charges for each GB, unless the load definition named the gateway. The way is now read from the route tables on AWS
  and from the subnet on Azure: a gateway or service endpoint is free, an interface or private endpoint has its own
  price, and a way that cannot be read gives a warning. 50 reads of 40 KB a second cost 376 dollars a month in
  the example, where it said 156.
- A step with `via` pays the way to a gateway in another zone in both directions, not in one.
- `stackweight compare` said "Nothing differs between these two versions." when the only difference was a
  resource that costs nothing, such as a schedule for scaling. It says how many resources differ.
- Times under ten minutes keep their first decimal in messages, so "Scaling reacts 2.5 min later" agrees with the
  table, and a wait just over a goal no longer reads as the goal itself.
- When a zone is lost and a group starts new instances in the others, the tables, the maps and "What scales, and
  when" say so at that moment. They showed the instances as gone until the zone worked again.
- "1 instances" and "1 ratio" are gone from the text of `stackweight load`.
- `stackweight load` took all memory when pods that go down to none, as KEDA's with `minReplicaCount: 0`, had a
  number of requests at once in the load definition. Such a group has one pod for work that never stops, and the
  table says "none there" where it starts with nothing.
- Nothing on a page is cut off or lies over another part from 320 pixels wide to a large screen. On a phone,
  the steps of a figure fit the screen.
- Moving or closing a panel while it is still opening no longer leaves it half shown.
- A scan that couldn't be read shows no price instead of $0, and the number of resources is the same on every page.
- Messages and links say in plain words what they do and where they lead.
- A scan that a worker had just taken when Redis went away stayed at "Parsing" for ever. It is taken up again
  after 21 minutes, the longest that a job may take.
- The first estimates after PostgreSQL was restarted ended with "Internal server error". The connection is
  made anew without anybody noticing.
- A folded box on the map says everything it shows to a screen reader: its cost a month too.
- A guide on [autoscaling and load distribution](https://morpheuslord.github.io/stackweight/getting-started/scaling/):
  from the code to the number of instances at each hour, what they cost, and which group and zone gets a request.
- A list or a mapping where a duration or a size belongs, or a number with hundreds of digits, stopped the
  command line with an error trace and the server with "Internal server error". The message names what was
  given.
- The API closed idle connections after five seconds, just before a proxy or the agent sent the next request
  on one. It keeps them longer than Caddy does.
- Two tabs with the same load definition: the second save silently took back what the first one changed. It
  is refused now and says which version was saved meanwhile; saving again puts it on top.
- Two people who changed two different settings of a project or an organisation in the same moment: the
  later save took the other one back, two-factor sign-in for everybody included.
- A scan stayed at "Parsing" or "Evaluating" for ever when Redis was away in the moment it was handed to a
  worker, or lost its last second. Every minute, scans that no job speaks of get a new one. The jobs of a
  worker that was killed are taken over within a minute, not after twenty. A scan that stops its worker
  three times, or takes longer than the limit, is marked as failed with the reason.
- When somebody removed a team, an alert or a project in the moment another person changed it, the second
  got "Internal server error". They are told that it changed meanwhile. While PostgreSQL or Redis is away,
  every answer says so and that it can be tried again, and no longer reads like a fault of the server.
- Two scans could not be compared on the server when a provider in them had no price list, such as Google
  Cloud without an API key. They are compared now, with that provider's parts named as not priced.
- What a free allowance or a plan's credit takes off is counted with the kind of cost it covers. A stack
  whose only traffic was free showed a negative sum under `usage` in `by_category`.
Terraform code is read closer to what Terraform itself makes of it:

- Resources inside a module are linked to what the module gets as input: a server to its subnet, a group to its
  launch template, a node group to its cluster. Before, a group whose template came from outside its module had
  no price. A link through a table of settings goes to the one row that is meant, no longer to all of them.
- A map or list in which one value is known only after apply keeps the rest. `merge`, `flatten`, `lookup` and
  the like no longer turn a whole `for_each` into one placeholder because of a subnet's id.
- Numbers are counted with Terraform's precision: `ceil(100 * 1.1)` is 110, not 111. New function: `log`.
- Sets are sets: in a loop over one, the key is the element, not a number.
- In `.tf.json` files, types, provider names and dependencies are read. Before, a variable with a type was
  unknown and a resource with a `provider` got the region of the default one.
- `nullable = false` gives the default for null. `count = "2"`, the types `list` and `map`, and null for a
  required attribute are read.
- A provider passed to an alias that a module declares, and OpenTofu's `for_each` in `provider`, give their
  region. `enabled = false` in OpenTofu's `lifecycle` leaves a block out.
- An override file replaces blocks that `dynamic` makes, instead of adding to them.
- Heredocs with quotes inside `${...}` are read, and `~}` strips no further than the end of the line there.
- `yamldecode` reads `010` as ten and `22:30` as text, as Terraform does.
- An index after `.*`, a splat inside a splat, a negative index for `element` and references that start with
  `resource.` are read.

Other fixes:

- Terraform: modules that are called from a linked file (`shared.tf -> ../shared.tf`) are read as part of the
  stack that calls them. Before, their folders were read as stacks of their own as well, and counted twice.
- A Kustomize file of replacements with an error, a Bicep file that can't be imported and an Ansible inventory that
  is not UTF-8 text are told. Before, what they say was left out without a word.
- Command line: a message about a usage, adjustments, scenario, profile or benchmark file names the file. Files
  that begin with a byte order mark, as Excel and Notepad save them, are read. A discount or credit for a cloud
  with a typo in its name, and a catalog or benchmark folder with nothing in it, are refused; before, they changed
  nothing without a word. A damaged price file, a benchmark file that is not text and figures too large to count
  with give a message instead of an internal error.
- Terraform and Ansible code that doubles with every line, such as a local that holds the last one twice, a module
  that calls the next one twice or a task file that imports itself twice, ends at a limit that is told. Before,
  the scan took all memory or never ended. The limits: 50,000 modules and resources in one root, 16 MiB of text or
  500,000 values in one Terraform value, 5,000 task files, and 5 MiB in one `.tf` file, as in other formats.
- Ansible: a play with a keyword that Ansible does not know, such as `task` for `tasks`, is told. Before, its tasks
  were missing without a word.
- Files that look like infrastructure code and can't be read are named, and count as left out: a template or
  manifest saved as UTF-16 without a mark or in another encoding, one over 5 MiB, a symbolic link, and a
  template, manifest or playbook with an error in the very line that says what it is. Before, everything in them was missing without a word.
  When nothing else is there, the error says why instead of only `no infrastructure code found`. Manifests that
  PowerShell saved as UTF-16 are read.
- Two resources with the same name in Terraform or CloudFormation are told, and so is a CloudFormation resource
  without a `Type` or with something beside it that no resource has, as when the next one is indented too far.
- Helm: a syntax error in `Chart.yaml` or a values file is told. Before, the chart was left out, or its values
  were taken as empty, without a word.
- `.inf`, `.nan` and numbers too large to hold no longer end the scan with an internal error, and neither does an
  Azure parameter file that is not text.
- Terraform: an argument that a module has no variable for is told: a typo, or a file of the module is missing.
- Terraform: a module whose `count` or `for_each` is not known is listed as unknown. Before, everything in it was
  counted once without a word.
- Ansible: a value under `[group:vars]` of an INI inventory is read as Ansible reads it. `region="eu-west-1"`
  kept its quotes, and `count=2` was text.
- CloudFormation: a nested stack's template was also counted as a stack of its own, so everything in it was
  counted twice, when the template that nests it is JSON on one line, has more than 600 characters after
  `TemplateURL`, or takes the location from a parameter, a map or `Fn::Join`.
- ECS services that run on their cluster's default capacity providers were free in Terraform, where those are
  set by `aws_ecs_cluster_capacity_providers`. A service's own providers now win over the cluster's.
- CloudFormation: tasks on `FARGATE_SPOT` were priced as tasks on demand.
- ElastiCache replication groups with only `ReplicasPerNodeGroup`, or whose shards have different numbers of
  replicas, were priced without their replicas.
- Terraform and Ansible: an Auto Scaling group with a mixed instances policy was priced as the type of its
  launch template instead of the first of its overrides, as it already was from CloudFormation.
- CloudFormation: the resources of a file that `AWS::Include` puts at the top of a template, named in its
  `Transform` section, were left out without a warning.
- CloudFormation: a DynamoDB global table was priced with the read capacity of the replica that comes first, not
  of the one in its own region, and without the capacity of its indexes.
- CloudFormation: databases whose engine is written with capitals (`Engine: MySQL`) were not priced.
- CloudFormation: Bot Control and account takeover prevention of a web ACL, the automatic deployments of an App
  Runner service, and MSK Connect connectors that scale by themselves were not priced.
- SAM: a function that its condition leaves out no longer makes the definition of a shared API unknown.
- ARM and Bicep: a SKU, disk type or machine size in another letter case (`premium_LRS`, `standard`,
  `Standard_D2S_v5`), which Azure takes, is priced like Azure's own spelling. A disk was priced as
  another kind, and the charges of a load balancer, a cluster's tier or a storage account were left out.
- ARM and Bicep: the nodes of an AKS pool and the data disks of a machine are read whatever the case of
  their property names (`"Count": 5`). A pool counted as one node.
- ARM and Bicep: a number or flag written as text, as string parameters give it (`"storageSizeGB": "128"`,
  `"reserved": "true"`), is read as Azure reads it.
- Bicep: `loadYamlContent` reads YAML 1.2, as Bicep does. A key or value `on`, `off`, `yes` or `no` was
  taken for true or false, so a condition on it could not be decided and its resource was billed.
- ARM and Bicep: an `existing` resource no longer lists the size or kind it was made with elsewhere as unknown.
- ARM and Bicep: an AKS pool with `osDiskSizeGB: 0`, as the published templates have it, gets the default disk
  of its machine size. It was priced as a disk of 4 GB.
- ARM and Bicep: the system disk of a machine or scale set that is kept on the host (`diffDiskSettings`) costs
  nothing. It was priced as a managed disk.
- Bicep: an ARM template that a Bicep file deploys as a module (`module a 'a.json'`) was read a second time as a
  template of its own, and its resources counted twice.
- ARM and Bicep: a resource that two modules or nested templates of one deployment declare under the same name
  and group is one resource, as in Azure, with the settings of the last. It was priced twice.
- ARM: a linked template is found when a SAS token in a plain string parameter ends its address.
- Azure: the data disks of a scale set (`data_disk`, `dataDisks`) are priced, one for each instance. They were
  left out of the total without a word, in every format.
- A comparison no longer calls a server changed when only the order of its disk blocks, or of the keys in a JSON
  text such as a policy, is another one.
- When the first Terraform deployment of a system moves to another framework, a comparison no longer takes the
  resources of the next one for those that were there before.
- `scan` and `push` see a resource that only got another name or moved to a module, and say so. Before, `push` said
  that nothing changed and recorded nothing, also when the load definition no longer found the resource.
- `blame` follows a resource through other names, modules and frameworks.
- **EBS volumes written inside an instance** (`ebs_block_device`), and the data volumes of a launch template,
  were left out without a word. They are billed now, and so are the IOPS and throughput of root volumes. An
  `io2` root volume has a price.
- **Azure SQL** General Purpose and Business Critical storage was 23% too low: Azure bills 30% more than the
  maximum size, for the log.
- **Azure load balancers** are charged by the rules in the code: nothing without one, and each rule after the
  fifth. The figure `rules_beyond_included` is gone. An **AKS** cluster pays for the load balancer it makes, 18.25
  dollars a month, also when its workloads are not in the stack.
- **SNS FIFO topics** pay their own rates, for requests and for the payload (`received_bytes_per_month`).
- **Kinesis** streams pay for data they keep longer than a day, which costs more than the shard itself. Kinesis
  and Firehose round up each record, not the sum.
- **EFS** provisioned throughput is billed above what the stored data earns.
- **OpenSearch** `io1` storage had the price of an IOPS, about half. Extra `gp3` throughput is billed.
- **FSx for Windows** pays for provisioned SSD IOPS.
- An ECS service on **Fargate Spot** was shown as priced, at nothing. It is named as not priced now, and a mix
  pays for its tasks on demand. Public addresses of tasks are billed.
- RDS databases with **extended support** switched off no longer pay for it.
- A **commitment** given as a percentage covers the memory of Fargate tasks, dedicated instances and mirrored SQL
  Server databases, and no longer the extra storage of a task, spot machines of Azure or serverless databases. The
  rate of an Azure savings plan is found for serverless databases.
- **RDS** never takes the price of reserved capacity that stands unused for that of an instance.
- **Dedicated instances** name the 2 dollars an hour that AWS adds once for the region. It is not in the total.
- An AWS image that is looked up by a **Windows, RHEL or SUSE** name brings its licence.
- A load that goes down to nothing no longer ends with a moment in which all requests are said to fail.

Loads over time and the distribution of requests, found by playing thousands of random groups:

- Ansible: thresholds and the timeout of a target group's health check count when no interval is given.
- Terraform: `probe_threshold` of an Azure load balancer's probe is read.
- Kubernetes: `target-group-attributes` of an ingress are read when there are spaces after the commas.
- Google: clients stay with their backend with `CLIENT_IP_NO_DESTINATION`, and don't with `CLIENT_IP_PORT_PROTO`.
- CloudFormation: stickiness policies of a classic load balancer are read, and so is how long their cookie holds.
- Istio: the policy of a DestinationRule (round robin, random, by a header or cookie, warm-up) decides which pod gets a request.
- Gateway API: Traefik, HAProxy, Contour and GKE hand out requests in turn; for other controllers the result says that a pod is taken at random.
- Errors and response times no longer rise in the minutes before an event starts: steps that are played together are not joined to the event by a line.
- Without cross-zone balancing, a zone that goes takes its zone's share of the requests with it, however few instances it has; instances that come back stand where they were.
- When instances leave and those left are too busy, only the requests of the leaving ones that outlast the drain time fail, not as many as the crowd that follows suggests.
- An instance that is back before its balancer noticed gets requests at once, not after passing its health checks.
- Requests in progress on an instance that goes at once fail, besides those that still come to it.
- A container with a CPU limit such as 1.5 and few requests at once is no longer taken to be slower than one CPU for a request that has it alone.
- When several instances die at once, each is noticed by checks of its own, and those not noticed yet get more of the requests: more of them fail than half a check period would give.
- Clients that a balancer keeps by a hash, such as client IP affinity, and that leave after a while no longer count as an overload for good when one instance has more of them for a time.
- An autoscaler whose fewest and most instances are the same number sets the size of its group. It was left
  out, so a managed instance group, ECS service, scale set or Deployment was played with the count of its own
  code. The same goes for `min` and `max` under `scaling` in a definition.
- A `min` above zero under `scaling` also holds for a group that the code lets go to zero.
- A managed instance group on Google Cloud grows by whole instances: from three to five, not to 4.5.
- An Azure rule whose average hovers around its threshold is read every period. With short steps it could add
  instances minutes late, or never.
- Figures of long quiet stretches stay whole when a group shrinks further than its load allows: errors under
  zero and fewer attempts than requests came out for some steps.
- Workers that scale on the length of a queue are followed in short steps after every change. Eight messages a
  second kept 7 to 11 pods running, depending on `step`, where KEDA runs 3.4.
- `scale_in` under `scaling` counts for a group whose code has step scaling too, instead of the code's own rule.
- Rules on the length of a queue take into account that it goes up and down by chance, as those on CPU and
  requests do. With few messages for each pod a quarter of the pods was missing.
- Groups that scale on their response time are followed in short steps after a change too. Their count depended
  on `step` by up to a fifth.
- What a table, a stream, an API or a function refuses costs nothing in a load over time.
- Throughput units of Event Hubs and shards of Kinesis take 1 MB a second or 1,000 messages, whichever comes first.
- API Management adds no unit while the last one is still being added.
- Messages wait while a queue's Lambda function grows by its 300 runs a minute, also within a long step.
- Tables of DynamoDB and Keyspaces with auto scaling follow what AWS documents. What is refused no longer counts
  as consumed, so a full table grows step by step; units go once the use is 20 points under the target; a
  smaller size takes as long to apply as a larger one; and a table is made smaller four times, then once an hour.
- A node of Redis or Valkey in ElastiCache does its commands on one core, however many CPUs it has.
- The cooldowns of a table's policy count, and a table that only has scheduled actions follows them.
- A request that asks several services one after the other no longer asks the later ones when an earlier one
  refused it, whatever the services are called and whether the calls are steps or `then` with `wait`. Before,
  the names decided it: a service that nobody reached any more could get, and scale for, the full load.
- A managed instance group on Google Cloud that is full grows by half of the instances whose CPU it knows, and
  one that isn't full gets all it needs.
- The cooldown of a simple scaling policy starts when what it added serves.
- Rules that ask for several low readings in a row wait longer when the readings vary by chance. Memory and
  network traffic vary too when a few large requests make them up.
- A reading leaves out the seconds of instances that came or went within it, and an instance stays in its
  warm-up until that is over, also within a long step.
- A HorizontalPodAutoscaler counts a new pod with the first full window of its CPU, 15 seconds earlier.
- A container with a CPU limit that works, asks another service and works again was held up for twice as long
  as it should be. Each part of the work now waits for itself only.
- Pods of two workloads that ask for room on the same nodes at once get it in the order in which requests come
  to them, and no longer by the names of their actions.
- Cloud Run costs for the time in which its instances have a request, whatever the number that overlap, and
  the instances kept as the minimum cost the idle price for the rest. A load over time used to share the
  requests' time by a quarter of the concurrency, which came out at half the bill or less. A service
  without a minimum costs nothing once its last instance is gone.
- What a request waits for when it asks several services at once is worked out about fifteen times quicker, and
  is right when one of them is rarely needed but slow: the average came out up to a fifth too low.
- A service with a CPU limit and a limit on its requests let the work of the services behind it wait no longer than
  its own CPU does, so response times came out up to a third too short.
- AWS: data between servers in several zones and a service without zones (Kinesis, Firehose, Step Functions,
  API Gateway, ECR, Secrets Manager and others) was charged as traffic between zones.
- Data that a NAT gateway takes in from another region was processed at the price of that region instead of
  the gateway's own.
- AWS: a network load balancer with cross-zone load balancing pays for the data it sends to other zones, and a
  function in a VPC for its data to a database or cache in another zone. Both were left out.
- Azure: data from North America or Europe to a region on another continent costs 0.05 dollars per GB, not the
  0.02 of a region nearby. The price is in the group `Intercontinental` of the price list, which `stackweight
  prices fetch azure` now takes along: fetch the prices again.
- RDS: a disk that has grown by itself by the priced month counts with its new size in the free backup storage
  of the region. The size in the code was used, so backups cost too much.
- Azure Cosmos DB: the free tier covers only the account it is switched on for. In a stack with a second account, it
  also paid for that account's throughput and storage.
- Ansible: files of `group_vars` win over the group variables of the inventory itself, those next to the
  playbook over those next to the inventory, and `group_vars` next to a playbook in a folder are read.
- Ansible: roles and includes run as Ansible runs them. A role runs again for other parameters; a loop on
  `include_role` or `include_tasks` runs it for each item; a role that is not to run leaves out the roles it
  depends on, which take its parameters; `tasks_from`, `vars_from`, `defaults_from` and `public` count; the
  variables of a play's roles are seen by the whole play; `set_fact` can build a list in a loop.
- Ansible on AWS: every volume of `ec2_instance` counts, not only the first, and so do its public address,
  detailed monitoring, tenancy and CPU credits; the provisioned IOPS and throughput of `rds_instance`; the
  address that `ec2_vpc_nat_gateway` makes by itself; Aurora clusters (`rds_cluster`) and their instances; and
  the other names the modules take for their arguments (`class`, `username`, `subnet_id`).
- Ansible on Azure: the compute of `azure_rm_postgresqlflexibleserver` had no price, and its standby was not
  seen. The data disks of a virtual machine count, and so does the public address the module makes for one
  without a network interface. A load balancer links to its public address.
- Ansible on Google Cloud: the disks, local SSDs, GPUs and public address of `gcp_compute_instance` count, and
  so does `preemptible`.
- Ansible: `with_nested`, `with_subelements`, `with_sequence` and `with_flattened`; the tests `version`, `match`,
  `search`, `contains`, `subset` and others; the filters `product`, `subelements`, `format`, `human_to_bytes` and
  others; and names in full, such as `ansible.builtin.combine`. What used them was unknown before.
- Ansible: `subnets.results | map(attribute='subnet.id')` gave the first subnet only, so a load balancer over
  several zones was charged for one. The results of a loop keep their items, so `selectattr('item', ...)`,
  `is skipped` and maps made from them have the right part.
- Ansible: the root volume of an `ec2_launch_template` was read as 8 GB of gp3 whatever it said, and a size
  written as text (`storage_size_gb: "64"`) was repeated, not multiplied. `module_defaults` may name a group
  in full (`group/amazon.aws.aws`).
- Ansible: sizes and switches written as text, as `multi_az=yes` and `allocated_storage=100` are, count as the
  module reads them. A database in two zones was priced as one.
- Ansible: a list or a number between `{% if %}` and `{% endif %}`, or before a line end (`loop: |`), stays one and
  is not text; `default(omit)` leaves out a setting inside a list or a map too, such as the `iops` of a volume.
- Ansible: what does not run makes nothing: tasks, blocks and roles tagged `never`, those with `check_mode: true`,
  what comes after `meta: end_play` or `end_role`, and a playbook whose `import_playbook` has a `when` that is
  not met. Its `vars` count, and so do the defaults of `vars_prompt` and a list of names in `vars_files`. A
  cloud module in a handler gets a warning.
- Ansible: the inventory and the roles are also found next to a folder of playbooks, without an `ansible.cfg`.
- CloudFormation: a nested stack's template was also counted as a stack of its own, so everything in it was
  counted twice, when the template that nests it is JSON on one line, has more than 600 characters after
  `TemplateURL`, or takes the location from a parameter, a map or `Fn::Join`.
- ECS services that run on their cluster's default capacity providers were free in Terraform, where those are
  set by `aws_ecs_cluster_capacity_providers`. A service's own providers now win over the cluster's.
- CloudFormation: tasks on `FARGATE_SPOT` were priced as tasks on demand.
- ElastiCache replication groups with only `ReplicasPerNodeGroup`, or whose shards have different numbers of
  replicas, were priced without their replicas.
- Terraform and Ansible: an Auto Scaling group with a mixed instances policy was priced as the type of its
  launch template instead of the first of its overrides, as it already was from CloudFormation.
- CloudFormation: the resources of a file that `AWS::Include` puts at the top of a template, named in its
  `Transform` section, were left out without a warning.
- CloudFormation: a DynamoDB global table was priced with the read capacity of the replica that comes first, not
  of the one in its own region, and without the capacity of its indexes.
- CloudFormation: databases whose engine is written with capitals (`Engine: MySQL`) were not priced.
- CloudFormation: Bot Control and account takeover prevention of a web ACL, the automatic deployments of an App
  Runner service, and MSK Connect connectors that scale by themselves were not priced.
- SAM: a function that its condition leaves out no longer makes the definition of a shared API unknown.
- ARM and Bicep: a SKU, disk type or machine size in another letter case (`premium_LRS`, `standard`,
  `Standard_D2S_v5`), which Azure takes, is priced like Azure's own spelling. A disk was priced as
  another kind, and the charges of a load balancer, a cluster's tier or a storage account were left out.
- ARM and Bicep: the nodes of an AKS pool and the data disks of a machine are read whatever the case of
  their property names (`"Count": 5`). A pool counted as one node.
- ARM and Bicep: a number or flag written as text, as string parameters give it (`"storageSizeGB": "128"`,
  `"reserved": "true"`), is read as Azure reads it.
- Bicep: `loadYamlContent` reads YAML 1.2, as Bicep does. A key or value `on`, `off`, `yes` or `no` was
  taken for true or false, so a condition on it could not be decided and its resource was billed.
- ARM and Bicep: an `existing` resource no longer lists the size or kind it was made with elsewhere as unknown.
- ARM and Bicep: an AKS pool with `osDiskSizeGB: 0`, as the published templates have it, gets the default disk
  of its machine size. It was priced as a disk of 4 GB.
- ARM and Bicep: the system disk of a machine or scale set that is kept on the host (`diffDiskSettings`) costs
  nothing. It was priced as a managed disk.
- YAML: a tag with escaped bytes that are no text, such as `!!%c0`, is an error with its line; it ended the scan.
- Ansible: a setting whose lists double with every variable is unknown at the limit on every machine. On a fast one it got
  a made-up value, and could take gigabytes of memory.

### Security

- Secrets in the code no longer reach the parsed result. In 1.0.1 and earlier, the values of Terraform's
  `sensitive` variables, passwords and tokens written in the code or in variable files, environment variables
  and the text of start scripts (`user_data`, also when read with `file()`) stayed in it. `stackweight parse`
  wrote them to its file, the agent sent them, and the server stored them and gave them to everybody
  who may read the project's results. They are now replaced by `***` before anything is written, sent or
  stored, for every format, and the server hides them again in what an older agent sends. Prices, load
  and links are the same. See
  [What is hidden](https://morpheuslord.github.io/stackweight/reference/parsed-stack/#what-is-hidden).
- Scans that a server stored before keep those values. If your code held secrets, change them, scan
  again and delete the older scans and backups:
  [what to do](https://morpheuslord.github.io/stackweight/deploy/backups-and-upgrades/#secrets-in-scans-from-101-and-earlier).
- A server that would not start because of a wrong setting printed parts of its other settings, which could
  include the database password, the Redis password or the single sign-on client secret, to its log. It
  now names the setting only. If a server of 1.0.1 or earlier failed to start that way, look through its log.
- A failed database statement no longer puts its values into the error.
- The web app runs on Next.js 16.5.3, which has the fixes of the Next.js security release of December 2026.
- Terraform: a password of four words or more that a file holds and the code trims, as in
  `trimspace(file("password.txt"))`, is hidden like other secrets read from a file.
- More secrets are hidden in what a scan holds: ARM and Bicep variables and entries of CloudFormation maps whose
  name says what they are, a password in an address that starts with an encoded sign such as `%24`, and the
  whole of a password with `&` or `,` in a connection string.
- A Terraform file of a few lines, whose locals hold each other many times over, no longer takes hours to look
  through for secrets.

## [1.0.1] - 2026-12-24

Maps the app from the client to the last service it calls: Cloudflare, Vercel, hosted databases,
data lakes and outside APIs next to the clouds, who can reach what, and what each request does.

### Added

- Cloudflare, Vercel, Netlify, Supabase, Neon, MongoDB Atlas and Upstash resources are priced
  from the prices the platforms publish: R2, Workers, KV, D1, Queues and zone plans, Vercel
  functions and data transfer, managed Postgres, MongoDB and Redis. Plan fees, included
  usage and monthly credits are counted once per account. Snowflake, Databricks and Redis
  Cloud resources are recognised and shown as unknown, because they publish no price list.
- Traffic between clouds and platforms is charged by where each end really runs: a database
  hosted in the same AWS region is regional transfer, one in another region is inter-region
  transfer, and only the rest is internet egress.
- `stackweight prices fetch` reads the platforms' pricing pages, and
  `stackweight prices check-pages` reports a price that is no longer where it was.
- The server reads those pages on the same schedule as the price lists. A price that has moved
  on its page keeps its last known value, and Admin > Prices names it. Discounts can be set
  for every platform.
- An access map, read from the stack's own rules: who can reach each resource (the internet,
  only Cloudflare, only CloudFront, named addresses, or its own network), and what each
  instance, function and service may do through its role. It understands security groups,
  network security groups, firewall rules, bucket policies, IAM, role assignments and Worker
  bindings, for Terraform and Ansible. `stackweight access` prints it and can fail a build
  when, for example, a load balancer behind Cloudflare also accepts traffic from anyone; the
  API serves it at `/scans/{scan_id}/access`.
- Values that are only known after apply keep the reference they were written with, so a policy
  for `"${aws_s3_bucket.media.arn}/*"` is followed to the bucket.
- An action can spell out its request: what it passes through, the CPU work, the data it pulls
  and stores, the services it calls and the reply. Stackweight works out the time (a function
  is billed while it waits), the traffic each way, the load on each resource and the cost of a
  request, per month and per million, and lists any step the stack's own security groups or
  roles would block.
- Services outside the stack. Addresses in the app's settings (Lambda environments, container
  definitions, app settings, Vercel and Netlify variables, start scripts) become services in
  the graph, by host name only. A definition can name them, price them (`per_call`,
  `per_gb_out`, `per_tb_scanned` and others), set their limits, and give a price to a resource
  that publishes none.
- Traffic from a private subnet to another platform is routed through the NAT gateway of its
  route table without a relation saying so, on AWS, Azure and Google Cloud.
- Data lakes and streams: Athena, Glue jobs and crawlers, Redshift and Redshift Serverless,
  Kinesis, Firehose and EMR Serverless; BigQuery, Bigtable and Spanner; Synapse, Data Factory,
  Event Hubs and Data Explorer.

- The web app shows all of it. The diagram draws every platform, the outside services and the
  clients, with the traffic between them. A Requests view draws each request on a time axis
  with its bytes, cost and blocked steps. An Access lens and an Access tab in the inspector
  say who can reach each resource and by which rule. The definitions form edits a request's
  steps and the prices of outside services.
- What moves between platforms each month and what it costs on both sides, per direction, in
  the evaluation and in the web app's Cost summary.
- Ansible: a function's environment, subnets and security groups are read from
  `amazon.aws.lambda`, and the start script from `amazon.aws.ec2_instance`, so outside
  services and access work the same as with Terraform.
- A weekly check that reads every published pricing page and fails when a price has moved.
- AI explanations can explain the access map and the requests, from the same computed results.

### Fixed

- When an evaluation process dies on a busy host, the log names how it ended instead of
  sometimes saying "no exit codes".
- Lambda requests above one million a month had no price: the free allowance row of the AWS
  price list was picked in place of the regional one.
- A block with one argument known only after apply (a role ARN, for example) no longer makes
  every charge that reads the block unknown.
- Google Cloud transfer is looked up under its current name ("Data Transfer Out", formerly
  "Egress"), and Azure internet egress uses the default routing instead of the cheaper
  internet routing option. Transfer between two Azure or Google Cloud regions is charged.

### Changed

- The PyPI page shows the full README, with images and links that work outside the
  repository. `tools/ci/pypi_readme.py` writes it from the README at the root and a test
  fails when the two differ.
- The README opens with what the tool answers and a three-line start, and no longer says that
  nothing has been released.

## [1.0.0] - 2026-12-23

The first stable release of Stackweight: it parses Terraform and Ansible stacks, models the
load a stack carries, prices it from the providers' own live price lists and shows the
result in a self-hosted web app, a command line and a scan agent for CI.

### Added

#### Parsing

- Safe zip extraction with path traversal, symlink, encryption, nested archive, entry
  count, streamed size and compression ratio checks.
- Stack detection for Terraform roots, Ansible roots and mixed stacks. Stacks with several
  roots merge into one graph; addresses get the root's path when needed and Ansible
  addresses start with `ansible.`.
- Alias-limited safe YAML loader with Ansible Vault and `!unsafe` handling.
- Terraform parser: file and override loading, expression evaluation, a built-in function
  subset, variable precedence, `count`, `for_each` and `dynamic` expansion, local and
  vendored modules, provider regions and data sources, reference edges, and golden test
  fixtures for AWS, Azure and GCP stacks.
- Ansible project loading: playbooks with imports, plays, blocks, static task includes,
  roles with defaults, vars and dependencies, INI and YAML inventories, `group_vars` and
  `host_vars`, and Ansible Vault files and values marked as unknown. Sandboxed templating
  with Ansible's common filters (lookups, undefined variables, vault values and blocked
  templates become unknowns with a reason), and variable precedence from role defaults to
  extra vars, with `set_fact` and registered results carried between tasks.
- Mapping files for `amazon.aws`, `community.aws`, `azure.azcollection` and `google.cloud`
  modules to canonical resource types, with loops, `when` conditions, `state: absent`,
  instance counts and `module_defaults`. Covered modules include `community.aws.elb_target`,
  `community.aws.elasticache`, `community.aws.sqs_queue` and
  `community.aws.elasticache_subnet_group`, read replicas and tags on `rds_instance`, log
  groups and NAT gateways. The docs page "Parse an Ansible stack" lists every module.
- Ansible resources are linked as Terraform's are: by reference edges from registered
  results (which point at the resource the module manages) and resource names, a listener's
  `TargetGroupName` to its target group, a cache's `cache_subnet_group` to its subnet
  group, with subnet, network, zone and region derived from linked resources. Load
  balancers and database subnet groups record every subnet they are placed in, and
  `amazon.aws.ec2_instance`'s `name` is its `Name` tag. A name that no task creates is
  reported with the warning `ansible_reference_not_found`.
- Attribute values that record where each value came from, and an `Unknown` marker that
  carries reasons through every calculation.
- Provider defaults fill attributes the code leaves unset, marked `default` or `assumed`
  with a reason, and never replace values from code, variables or overrides. Data source
  assumptions from the catalog reach the parser (`aws_region` from the provider region, zone
  names for `aws_availability_zones` and `google_compute_zones`), per region, and turn off
  when the configuration sets an argument that changes the result.
- Derived resources that a configuration implies, such as a multi-AZ database standby, one
  load balancer node per zone and instance root volumes.
- Resource graph building: catalog edges, zones worked out through subnets, and the
  diagram's provider, region, network, zone and subnet groups with security group hulls.
- Resource, edge and `ParsedStack` models with a published JSON Schema, and
  `stackweight schema export`. `stackweight parse PATH --out FILE` parses a directory or zip
  into one `ParsedStack` file, with `--var-file`, `--var`, `--workspace` and `--extra-var`.
- Two Terraform and Ansible test pairs describing the same infrastructure: `aws_test_stack`
  and the realistic web shop `aws_realistic` (CloudFront, an application load balancer,
  API servers and queue workers in two zones, Redis, Multi-AZ PostgreSQL with a read
  replica, SQS with a dead-letter queue, NAT egress and log groups). A parity test requires
  both versions of each to give the same resources, links, placement, priced attributes and
  estimate, and for the realistic pair the same utilisation, first bottleneck, load flow
  and priced usage.

#### Load model and definitions

- Load definition files: drivers, actions, operations and relations in YAML with CEL
  rates, checked for unit mistakes, unknown drivers, relation cycles and targets missing
  from a scan. `stackweight schema export-definitions` writes their schema.
- Relations: splits, `then` hops, cache misses (`miss_to`, which can be a hop with its own
  `split` and `then`), replicas and `via` gateways to any target; `actions` limits a
  relation to those actions' units; `runs_on` starts an action's operations on the
  resources it runs on (queue consumers, scheduled jobs). Selectors match derived nodes
  only through `derived` (`standby`, `node`) or by address. A unit of work that starts at a
  resource a relation targets stays on it.
- A definition-level `time_profile` used when the scenario has none, a `usage` section for
  figures the load cannot measure (bytes stored, backups, a load balancer's connections),
  `viewers` for the share of viewers per edge geography (`united_states`, `europe`,
  `india`, `japan` and so on), and `bytes_each` on any counted operation, with assumed
  defaults for `db_read` (2 KiB), `db_write`, `cache_read`, `cache_write` and
  `queue_message` (1 KiB each). DynamoDB relations take `consistency` (`eventual` by
  default, `strong` or `transactional`).
- Load drivers and action rates normalised to per second, scenario driver values, a driver
  scale and an hourly time profile, with a derivation trace for every figure.
- Load routing to demand per resource and dimension at average and peak, data flows for
  the estimate engine (NAT processing, cross-zone transfer, egress), data-flow edges,
  demand that no resource serves, and `hops`: how much of each action moves along each
  relation, including where traffic enters from and leaves to `internet`.
- Utilisation against benchmark capacity with low, mid and high bands, `not assessable`
  with a reason, bottleneck ranking and saturation scales.
- Benchmarks: entries with a cited source and retrieval date, matched by the most specific
  configuration, a library of 17 entries for AWS, Azure and Google Cloud, project results
  layered over it, capacity formulas from instance specifications (EC2 CPU time from the
  published vCPU count, RDS connections from the default `max_connections` of PostgreSQL
  and MySQL), importers for pgbench, sysbench, k6 and JMeter output, and
  `stackweight benchmarks validate`.
- Load division per action and resource, usage for pricing from the catalog's usage
  mappings, a time-of-day series and load sweeps. The sweep routes each action once and
  adds the actions up at each point's rates, prices again only what changed between
  points, and computes points coarse first (a 20-point sweep of the 500-resource test stack
  takes about 0.55 s).
- Scenarios: overrides, toggles, added resources, attribute and variable fills, usage
  figures entered by hand, the month to price, and comparison. The `Evaluator` runs load
  and estimate together with an input hash; a performance test holds a synthetic
  500-resource evaluation to a 300 ms budget. The core evaluator takes an optional progress
  callback.
- A CEL expression wrapper with source, nesting and cost limits, reference listing and
  unknown propagation, on `cel-expr-python`; size and duration units and the 730-hour month.

#### Pricing and the cost engine

- Price fetchers for the AWS Price List Bulk API, the Azure Retail Prices API and the GCP
  Cloud Billing Catalog API (which needs a free Cloud Billing API key), with streaming, rate
  limits, retries and resume points. Every region of every provider is priced by default.
  CloudFront's edge prices are copied into each region for every geography, and AWS
  cross-zone transfer and internet egress read the `AWSDataTransfer` price list.
- Price snapshot files (gzip JSON Lines) checked against their row count and SHA-256, and
  `stackweight prices fetch`, `prices import` and `prices verify`.
- Price selection with catalog tie-break rules; prices are `Decimal`, a lookup never uses
  another region's price, and each AWS lookup matches the standard price row (not extended
  support, regional NAT gateway or annotation variants), checked against real ap-south-1
  and us-east-1 rows.
- Seed catalog for AWS, Azure and Google Cloud: 76 cost models, free types, provider
  defaults, edge rules, usage mappings, 20 hidden-cost rules with short titles and
  `unless` conditions, and expansion rules, each citing the provider pages it was written
  from. Price filters take `*` at either end, `_not_contains` and the case-insensitive
  `_isuffix`. Published vCPU and memory figures for Azure VM sizes and Compute Engine
  machine types, and Cloud SQL sizes from `settings[0].tier`, custom tiers included.
- Estimate engine: line items with quantity, unit price, monthly cost, price SKU, snapshot
  id and the source of every input; resource states (free resources say why), totals by
  provider, category and service, a coverage score, hidden-cost line items, discounts and
  commitments as negative line items, a low and high cost range, and a display currency.
- Every unpriced part of an estimate says why: `unpriced` notes with a `code`
  (`prices_not_downloaded`, `price_download_running`, `region_not_downloaded`,
  `no_price_in_region`, `usage_not_set` with the `usage_keys` to set, `value_unknown`,
  `region_unknown`, `not_in_catalog`, `provider_needs_key`, `cannot_compute`) and a
  `message`, in the API, the JSON export and the CSV export's `why_unpriced` column.
- Volume tiers run on the account's total use of a price: line items on the same price are
  tiered once and the cost shared back by quantity (`tier_pool`).
- Always-free allowances from each provider's `free_allowances.yaml` (for AWS: CloudFront 1
  TB and 10 million requests, 100 GB of internet egress, SQS and SNS 1 million requests,
  CloudWatch Logs 5 GB, Lambda 1 million requests and 400,000 GB-seconds, KMS 20,000
  requests, DynamoDB 25 GB and 25 read and write units; Azure and Google Cloud
  equivalents), taken off once per account as negative lines. The project setting "Apply
  free allowances" (on by default) turns them off.
- Charges that follow the traffic: CloudFront data out, requests and data sent to the
  origin per viewer geography (Azure Front Door's edge-to-origin transfer too); cross-zone
  transfer between app servers and databases or caches, the expected crossing share where
  the provider picks the zone, and the cross-zone leg to a NAT gateway; NAT processing of
  calls to managed services. Flows to regional services and load balancers pay no
  cross-zone charge.
- Charges that follow time and configuration: stored data that grows every month up to the
  priced month (`load_inputs.month`, `--month`, month 1 by default); archived CloudWatch
  logs derived from ingestion and `retention_in_days`; RDS and Aurora backup storage
  derived from `backup_retention_period` less AWS's free allowance; serverless compute time
  from the load's latency; load balancer capacity units billed hour by hour; the Secrets
  Manager secret of `manage_master_user_password`, CloudWatch alarms and Infrequent Access
  log groups; public IPv4 addresses and interface endpoint hours from `subnet_count`.
  Figures that rest on an assumption mark their line items as assumed.
- Cheaper alternatives next to the estimate, not in its totals: the cheapest CloudFront
  flat-rate plan the usage fits (figures in the catalog's `plans.yaml`) and an S3 gateway
  endpoint where S3 traffic pays NAT processing.
- `stackweight estimate PATH --prices FILE` and `stackweight evaluate PATH --prices FILE
  --definitions FILE` (with `--scenario`, `--usage`, `--adjustments`, `--benchmarks`,
  `--sweep` and `--month`), with table or JSON output, the alternatives under the total and
  a progress line on a terminal (`--quiet` turns it off). Golden estimates cover the
  dating-app fixture stack ($338.10 a month with fixture prices).

#### Price library

- Prices are pulled live from the providers on each installation: the scheduler queues a
  download on start for each provider that has no prices yet, then refreshes on
  `PRICING_REFRESH_CRON`. `PRICING_REGIONS` optionally narrows the regions, and
  `PRICING_KEEP_SNAPSHOTS` sets how many downloads are kept.
- Price storage in PostgreSQL with snapshot refresh and import, `GET /pricing/status`,
  `POST /pricing/refresh`, `POST /pricing/import` and the `stackweight-server pricing`
  commands. Expression indexes on `instanceType` and `productFamily`, a hash index on the
  SKU and table statistics after every download keep lookups fast (the realistic stack
  against the full AWS table evaluates in about 0.15 s); price rows are streamed in chunks.
- Admin > Prices: each provider's active snapshot (rows, source, pull time, services, disk
  use), a pull in progress, the last failed pull and its reason, Pull now (audited), the
  next scheduled pull, kept snapshots, coverage per service and region, and a search of
  price rows by provider, service, region, SKU, attribute text and term. Endpoints
  `GET /pricing/library`, `/pricing/coverage` and `/pricing/search` for instance
  administrators and `GET /pricing/rows/{provider}/{sku}` for every signed-in user.
- When a provider's prices become active, the `reprice_baselines` job evaluates again every
  scan baseline that read another snapshot or none, so no scan keeps an out-of-date total.

#### Estimates, scans and the web app

- App shell with the organisation switcher, a Ctrl+K command palette, the theme switch and
  tabs for the organisation (Projects, Members, Teams, Invitations, Audit log, Settings) and
  the project (Overview, Scans, Definitions, Benchmarks, Coverage, Access, Settings).
- A black and white look in light and dark themes; colour is used only for load bands, cost
  going up or down, warnings and errors. Radix dialogs, menus, tooltips and toasts, and GSAP
  motion that turns off with reduced motion.
- Sign-in page with "Keep me signed in", the TOTP step, single sign-on and, when the server
  can send mail, "Forgot it?" with /forgot-password and /reset-password pages.
- Projects page with readouts across projects (monthly with its range, hidden costs,
  weighted coverage, saturating projects) and a **Mine** filter. The project overview shows
  the baseline, its largest hidden costs, the scan history with each scan's first
  bottleneck and monthly change, and upload and agent cards.
- Scans: each scan has a number in its project that is never reused and an optional name.
  Rename, Edit files and Delete from the Scans table and workspace header; Edit files opens
  a file tree and Monaco editor, Save as new scan makes a revision linked to the original,
  and Compare shows them side by side. Totals with nothing priced read "Unknown" or
  "Partial: N items not priced", never $0.
- Scan workspace: an instrument row with the scenario, the view (Load, Cost, Bottlenecks,
  Division; keys 1 to 4), the monthly total and range, coverage and first bottleneck, with
  Compare, Save as scenario and exports; drivers on log scales with the time profile; a
  status line counting resources, free, unpriced and assumed items.
- Diagram with four views: Network (compact containment frames packed by request flow,
  orthogonal edges, readable zoom), Flow (request-flow layers), Flat (a sortable table) and
  Load flow (traffic from each driver through the services to storage or outside the
  stack, line width by requests per second, utilisation per node, the top three bottlenecks
  ranked, Trace for one driver's path). Estimate updates keep the zoom, scroll and
  selection. The Load lens shows a resource's share of traffic where it has no capacity
  figure.
- Inspector: with nothing selected, a plain-language summary of the whole stack for the
  active view (load, cost, bottlenecks, division); for a selected resource, a short summary
  and Load, Cost, Attributes and Why tabs, settings named in words, each cost line's reason
  when unpriced and the price row it used ("Price used"), and "Try a bigger class", which
  compares classes and applies the cheapest under 70% as a scenario.
- Charts from the status bar: capacity used per dimension (radar or bars), the division
  sankey, load sweep, heatmap, sunburst and waterfall, each saying why when it has nothing
  to draw. The first sweep points draw as soon as they are computed.
- Progress for long calculations with the step and time left ("Load sweep: point 7 of 20,
  about 12 s left") in the upload card, over the diagram, in the status bar and in the
  charts; a failed calculation shows the error with a Try again button.
- Coverage page: what the latest scan could not price or had to assume, grouped by reason,
  with fields to fill and the effect before Apply saves them as a new scenario.
- Definitions editor: a plain-language form beside a Monaco script view with YAML
  highlighting, schema checks as you type and the server's diagnostics as markers; each
  save is a new version validated against the latest scan.
- Benchmarks screen with the library, the project's entries and an import form; Access with
  people, teams and agent keys; project settings for default regions per provider, display
  currency, upload retention, discounts and commitments, the month to price, where the
  users are and free allowances; deleting a project after typing its slug.
- Optional AI explanations of computed results, off by default. A superadmin picks
  OpenRouter, Anthropic, OpenAI or Ollama in Admin settings (provider, model, API key or
  Ollama base URL, Send test prompt) and each organisation turns them on
  (`ai_explanations`). The Inspector then has Explain buttons per view and resource, an
  "Ask about this scan" box and a "What gets sent" preview. Only computed results are
  sent, never file contents, other attribute values, secrets or emails.
- Mock mode on fixture data (`--build-arg STACKWEIGHT_MOCK=1`), loading skeletons, empty
  states, axe checks, and screenshots of every main screen in both themes.

#### Server, accounts and admin

- Database layer on SQLAlchemy and Alembic with UUIDv7 keys; the API container applies
  migrations on start.
- Sign-in with email and password, TOTP with recovery codes (an organisation can require
  it), single sign-on through OpenID Connect, "Keep me signed in" (`SESSION_REMEMBER_DAYS`,
  30 by default) and password reset by email (`stackweight-server reset-password` on
  servers without mail).
- Role-based access control with organisation roles and project grants to users and teams;
  organisations, members, invitations (resend gives a new 7-day link), teams and an audit
  log with filters, actor names and paging; instance events for superadmins at
  `GET /api/v1/admin/audit`.
- Projects record who created them; the project list carries `mine`, `my_role`,
  `my_permissions`, settings and the latest baseline in a fixed number of queries.
- Agent keys with scopes `scan.submit` (the default), `results.read` (read the project's
  scans and evaluations, for failing CI on cost or load) and `scans.manage`; a key without
  the scope gets 403 `agent_key_scope_missing`.
- Scan ingestion of zip uploads and gzip agent submissions, background parse and
  evaluation jobs on Dramatiq, and progress as server-sent events. Scan, scenario
  (`ETag` and `If-Match`), evaluation, compare and export endpoints; `PATCH`/`DELETE
  /scans/{id}`, scan files and `POST /scans/{id}/revisions`; definition sets, benchmarks
  and `GET /catalog/options`. The OpenAPI document is checked in with a CI check.
- Evaluations run in a pool of worker processes (`EVAL_WORKERS`). Unsaved results are kept
  in Redis by input hash for `EVALUATION_CACHE_MINUTES` (60 by default). A pool broken by a
  killed process is replaced once and the evaluation retried; after that the API answers
  503 and `/readyz` reports the restarted pool.
- Outgoing mail through Gmail, the Resend API or any SMTP server (`MAIL_PROVIDER`,
  `MAIL_FROM`, `SMTP_SECURITY`, `RESEND_API_KEY`), with `stackweight-server mail test`.
- Instance administration for superadmins: users (disable, enable, grant or revoke
  superadmin; the last superadmin is kept), organisations, prices, mail and AI settings.

#### Agent

- `stackweight agent login`, `scan` and `status` parse a stack locally and send only the
  gzip `ParsedStack`, with `--dry-run`. `scan` prints the scan's page in the web app and
  `--wait` follows it until it is estimated. `stackweight agent scans list`, `rename` and
  `delete`.
- Standalone executables for Linux (x86_64, aarch64) and Windows (x86_64); on macOS,
  `pip install stackweight` runs the agent. GitHub Actions and GitLab CI examples.

#### Deployment

- Container images for the server (API, worker, pricing worker, scheduler) and the web app,
  built natively for amd64 and arm64: multi-stage, pinned base images, non-root, health
  checks, no compilers at runtime.
- Docker Compose deployment in `deploy/compose` with PostgreSQL, Redis, an optional Caddy
  HTTPS profile and a `pricing-worker`, the only service with outbound internet access.
- `deploy/komodo`: a single-file Compose stack for Komodo with passwords from `.env`, bind
  mounts, LAN ports, health checks, 2 evaluation processes, and a Cloudflare Tunnel service.

#### Documentation

- MkDocs Material site on GitHub Pages: install, homelab, Komodo, email and AI setup,
  parsing Terraform and Ansible, evaluating load, a realistic example, the web app and
  agent, pricing references (how providers build prices and known gaps, with a line-by-line
  check of the shop stack: $2,772.03 a month for month 1), catalog format, CLI, Python API,
  HTTP API, configuration, security model, release verification and OpenSSF evidence.

#### Project and release process

- uv workspace, ruff, strict mypy, pytest with a 90 percent coverage floor, pre-commit and
  a commit message check; Apache 2.0 licence, governance, code owners and templates.
- CI: lint, types, tests, schema and OpenAPI checks, Gitleaks, Semgrep, pip-audit, CodeQL,
  Codacy, Trivy on `main`, licence checks, lychee link checks, Atheris fuzzing, Playwright
  and compose end-to-end tests with RBAC specs, and OpenSSF Scorecard. Actions pinned by
  SHA; a seven-day dependency cooldown.
- Releases publish to PyPI through Trusted Publishing with PEP 740 attestations, and attach
  `SHA256SUMS`, Sigstore signatures, build provenance, CycloneDX SBOMs, the OpenAPI
  document, the schema and price snapshots. Images on GHCR are cosign-signed with SBOMs.
  The release checks that CI passed on the tagged commit.
- OpenSSF Best Practices passing badge (project 18398).

### Security

- Passwords are hashed with Argon2id (64 MiB, 3 iterations, 4 lanes) and rehashed on
  sign-in when the parameters change.
- Session, invitation, password reset and second-factor challenge tokens are 256-bit random
  values stored only as SHA-256; reset links are single-use, valid for 30 minutes and end
  every session of the account. Session cookies are `HttpOnly`, `Secure` and
  `SameSite=Lax`, last for the browser session (or `SESSION_REMEMBER_DAYS` with "Keep me
  signed in"), and expire after 12 hours idle or 7 days otherwise.
- Unsafe cookie-authenticated requests need a CSRF token that matches the cookie and the
  session. Sign-in, second factor, password change, resets and invitations are rate
  limited.
- TOTP secrets are encrypted with Fernet keys from `SECRET_KEY_ENCRYPTION` and each code
  works once; AI provider keys are sealed with the same keys and only their last four
  characters are shown. The single sign-on cookie holds its
  flow secret encrypted, and the challenge token stays in memory in the web app.
- Agent keys are stored as a prefix and SHA-256 hash, compared in constant time, scoped and
  rate limited. The agent reads its key from `STACKWEIGHT_AGENT_KEY`, a key file or the
  keyring, never writes or prints it, requires HTTPS (except localhost with `--allow-http`)
  and does not follow redirects.
- Uploads, agent payloads and request bodies (`MAX_REQUEST_BODY_BYTES`, 10 MiB) are limited
  while read; agent payloads are schema-checked; scan failures keep no traces or file
  contents; progress streams close after 30 minutes. Edited scan files go through the same
  extractor, path checks and parser sandbox as uploads.
- A price refresh that loses more than 20 percent of a service's rows is refused unless
  forced. CSV exports prefix cells that spreadsheets would run as formulas.
- The web app sends a nonce-based Content-Security-Policy, HSTS, `nosniff`,
  `Referrer-Policy`, `X-Frame-Options`, `Cross-Origin-Opener-Policy` and a
  `Permissions-Policy`; only the Monaco pages allow inline `<style>` elements. DOMPurify is
  pinned to 3.5.1.
- AI explanations send only computed results, are time limited, token capped and rate
  limited per person, log only provider, model, token counts and duration, and are audited.
- The web image runs on Node.js 24 with current Alpine package updates, Compose on Redis 8.
  CI tools are installed from hash-pinned files and Codacy and CodeQL findings are fixed.

### Upgrading from a 1.0.0.dev release

- Replace the Komodo compose file with the one in `deploy/komodo`; the new mail, AI,
  `GCP_PRICING_API_KEY`, `PRICING_KEEP_SNAPSHOTS` and `EVAL_WORKERS` settings need it. Remove
  any `PRICING_REGIONS` line from `.env` to price every region.
- Migrations run when the API starts. The scheduler downloads AWS prices again by itself
  and `reprice_baselines` re-evaluates old baselines; download prices again to price
  viewers outside a region's own geography.
- Agent keys made before scopes keep `scan.submit` only, and projects made before
  `created_by` count as mine only by grant.
