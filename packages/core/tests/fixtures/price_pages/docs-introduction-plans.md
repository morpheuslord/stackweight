Compare Neon's Free, Launch, and Scale plans: compute rates ($0.106/CU-hour on
  Launch, $0.222/CU-hour on Scale), storage ($0.35/GB-month, unlimited on paid

## Plan overview

| Plan feature                                          | **Free**                                                           | **Launch**                                 | **Scale**                                                                                         |
| ----------------------------------------------------- | ------------------------------------------------------------------ | ------------------------------------------ | ------------------------------------------------------------------------------------------------- |
| [Price](#price)                                       | $0/month                                                           | Pay for what you use                       | Pay for what you use                                                                              |
| [Who it's for](#who-its-for)                          | Prototypes, side projects, and small teams                         | Startups and growing teams                 | Production-grade workloads and larger companies                                                   |
| [Organization members](#organization-members)         | Unlimited                                                          | Unlimited                                  | Unlimited                                                                                         |
| [Projects](#projects)                                 | 100                                                                | 100                                        | 1,000 (can be increased on request)                                                               |
| [Branches](#branches)                                 | 10/project                                                         | 10/project                                 | 25/project                                                                                        |
| [Extra branches](#extra-branches)                     | Not available                                                      | $1.50/branch-month (prorated hourly)       | $1.50/branch-month (prorated hourly)                                                              |
| [Compute](#compute)                                   | 100 CU-hours/project                                               | $0.106/CU-hour                             | $0.222/CU-hour                                                                                    |
| [Autoscaling](#autoscaling)                           | Up to 2 CU (8 GB RAM)                                              | Up to 16 CU (64 GB RAM)                    | Up to 16 CU autoscaling, or fixed sizes up to 56 CU (224 GB RAM)                                  |
| [Scale to zero](#scale-to-zero)                       | After 5 min                                                        | After 5 min, can be disabled               | Configurable (1 minute to 1 week, or always on)                                                   |
| [Read replicas](#read-replicas)                       | 3/project                                                          | 6/branch                                   | 6/branch                                                                                          |
| [Storage](#storage)                                   | 1 GB/project, 20 GB account total                                  | $0.35/GB-month                             | $0.35/GB-month                                                                                    |
| [Public network transfer](#public-network-transfer)   | 5 GB per project included                                          | 500 GB per project included, then $0.09/GB | 500 GB per project included, then $0.09/GB                                                        |
| [Monitoring](#monitoring)                             | 1 day                                                              | 3 days                                     | 14 days                                                                                           |
| [Metrics/logs export](#metricslogs-export)            | Not available                                                      | Not available                              | ✅                                                                                                |
| [Logs](#logs)                                         | Free during beta                                                   | Free during beta                           | Free during beta                                                                                  |
| [Spending notifications](#spending-notifications)     | Not available                                                      | ✅                                         | ✅                                                                                                |
| [Instant restore](#instant-restore)                   | No charge, up to 6 hours                                           | $0.20/GB-month                             | $0.20/GB-month                                                                                    |
| [History window](#history-window)                     | 6 hours, up to 1 GB of changes                                     | Up to 7 days                               | Up to 30 days                                                                                     |
| [Snapshots](#snapshots)                               | 1 manual snapshot                                                  | 100 manual snapshots, $0.09/GB-month       | 100 manual snapshots, $0.09/GB-month                                                              |
| [Auth](#auth)                                         | Up to 60k MAU/project                                              | Up to 1M MAU/project                       | Up to 1M MAU/project                                                                              |
| [Object Storage](#object-storage)                     | 5 GB/project                                                       | $0.023/GB-month                            | $0.023/GB-month                                                                                   |
| [Functions](#functions)                               | 10 active / 400 waiting Capacity-Hours, 1M invocations per project | $0.10/$0.025/Capacity-Hour, $0.60/M        | $0.12/$0.03/Capacity-Hour, $0.60/M                                                                |
| [AI Gateway](#ai-gateway)                             | Prepaid credits                                                    | Prepaid credits                            | Prepaid credits                                                                                   |
| [Data API](#data-api)                                 | No separate charge                                                 | No separate charge                         | No separate charge                                                                                |
| [Realtime](#realtime)                                 | Free during beta                                                   | Free during beta                           | Free during beta                                                                                  |
| [Private network transfer](#private-network-transfer) | Not available                                                      | Not available                              | $0.01/GB                                                                                          |
| [Compliance and security](#compliance-and-security)   | Not available                                                      | Protected branches                         | SOC 2, ISO, GDPR, [HIPAA](/docs/security/hipaa), Protected branches, IP Allow, Private Networking |
| [Uptime SLA](#uptime-sla)                             | Not available                                                      | Not available                              | ✅                                                                                                |
| [Support](#support)                                   | Community                                                          | Billing support                            | Standard (additional options for higher-volume customers)                                         |

## Plan features

### Price

Invoices under $0.50 are not collected.

On the **Free** plan, there is no monthly cost. You get usage allowances for projects, branches, compute, storage, and more, for $0/month.

### Who it's for

### Organization members

### Projects

### Branches

### Extra branches

Cost: **$1.50/branch-month** (~$0.002/hour).

Example: The Launch plan includes 10 branches/project. You create 2 extra branches for 5 hours each → 10 extra branch-hours × $0.002/hour = ~$0.02 total.

### Compute

| Compute Unit | RAM    |
| ------------ | ------ |
| .25          | 1 GB   |
| .5           | 2 GB   |
| 1            | 4 GB   |
| 2            | 8 GB   |
| 3            | 12 GB  |
| ...          | ...    |
| 56           | 224 GB |

**Launch**: $0.106/CU-hour
**Scale**: $0.222/CU-hour

#### Compute with autoscaling

#### Compute with scale to zero

### Autoscaling

### Scale to zero

### Read replicas

### Storage

- **Launch**/**Scale plan storage cost**: $0.35/GB-month

#### Unlimited storage

### Public network transfer

- **Launch**: 500 GB per project per month, then $0.09/GB
- **Scale**: 500 GB per project per month, then $0.09/GB

### Monitoring

### Metrics/logs export

### Logs

### Spending notifications

### Instant restore

- **Launch**: Up to 7 days, billed at $0.20/GB-month
- **Scale**: Up to 30 days, billed at $0.20/GB-month

### History window

### Snapshots

**Pricing**: Snapshot storage is billed at $0.09/GB-month.

### Auth

### Object Storage

- **Storage**: $0.023/GB-month. Only stored volume is metered; there's no per-operation charge.

### Functions

| Metric          | **Launch**           | **Scale**           |
| --------------- | -------------------- | ------------------- |
| Active compute  | $0.10/Capacity-Hour  | $0.12/Capacity-Hour |
| Waiting compute | $0.025/Capacity-Hour | $0.03/Capacity-Hour |
| Invocations     | $0.60/M              | $0.60/M             |

### AI Gateway

### Data API

### Realtime

### Private network transfer

Billed at $0.01/GB for network transferred to and from Neon. You'll only see this on your bill if you enable this feature.

### Compliance and security

### Uptime SLA

### Support

## Usage metrics

| Console metric       | Invoice line item(s)                                                                                                                      |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| **Compute**          | Database compute, CU-hour                                                                                                                 |
| **Storage**          | Database storage (root branches), GB-month <br/> Database storage (child branches), GB-month                                              |
| **History**          | Database storage (instant restore), GB-month <br/> Database storage (snapshots), GB-month                                                 |
| **Network transfer** | Public network transfer, GB <br/> Private network transfer, GB (if [Private Networking](/docs/guides/neon-private-networking) is enabled) |
| Not shown            | Database extra branches, branch-month                                                                                                     |
| Not shown            | Function compute (active), capacity-hour <br/> Function compute (waiting), capacity-hour <br/> Function invocations, million              |
| Not shown            | Object storage, GB-month                                                                                                                  |

## Invoice metrics

| **Metric**                                       | **Description**                                                                                                                                                                  |
| ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Database compute, CU-hour**                    | Total compute usage in **CU-hours** (Compute Unit hours). [Learn more](/docs/introduction/plans#compute).                                                                        |
| **Database extra branches, branch-month**        | Number of extra branches beyond your plan allowance, metered hourly. [Learn more](/docs/introduction/plans#extra-branches).                                                      |
| **Database storage (instant restore), GB-month** | Storage used for **instant restore**, billed per GB-month. [Learn more](/docs/introduction/plans#instant-restore).                                                               |
| **Database storage (child branches), GB-month**  | Data storage for child branches (minimum of delta or logical size), billed per GB-month. [Learn more](/docs/introduction/plans#storage).                                         |
| **Database storage (root branches), GB-month**   | Data storage for root branches, billed per GB-month. [Learn more](/docs/introduction/plans#storage).                                                                             |
| **Database storage (snapshots), GB-month**       | Storage used for branch snapshots, billed per GB-month. [Learn more](/docs/introduction/plans#snapshots).                                                                        |
| **Private network transfer, GB**                 | Bi-directional data transfer to and from your databases over private networking (for example, AWS PrivateLink). [Learn more](/docs/introduction/plans#private-network-transfer). |
| **Public network transfer, GB**                  | Outbound data transfer (egress) from your databases to the public internet. [Learn more](/docs/introduction/plans#public-network-transfer).                                      |
| **Function compute (active), capacity-hour**     | Neon Functions compute for time your code is actively using the CPU. [Learn more](/docs/introduction/plans#functions).                                                           |
| **Function compute (waiting), capacity-hour**    | Neon Functions compute for time your code waits on I/O, billed at a lower rate. [Learn more](/docs/introduction/plans#functions).                                                |
| **Function invocations, million**                | Number of times your functions are called. [Learn more](/docs/introduction/plans#functions).                                                                                     |
| **Object storage, GB-month**                     | Stored Object Storage volume. [Learn more](/docs/introduction/plans#object-storage).                                                                                             |

## Usage-based cost examples

### Launch plan

  - Compute: ~10 CU-hours = 1 CU × 10 hours: **$1.06**
    _(10 CU-hours × $0.106/CU-hour)_
  - Root branch storage: 2 GB: **$0.70**
    _(2 GB × $0.35/GB-month)_
  - Child branch storage: 1 GB: **$0.35**
    _(1 GB × $0.35/GB-month)_
  - Instant restore history: 1 GB: **$0.20**
    _(1 GB × $0.20/GB-month)_

    **Amount due:** **$2.31**

  - Compute: ~120 CU-hours = 1 CU × 120 hours (about 5 billable days): **$12.72**
    _(120 CU-hours × $0.106/CU-hour)_
  - Root branch storage: 20 GB: **$7.00**
    _(20 GB × $0.35/GB-month)_
  - Child branch storage: 5 GB: **$1.75**
    _(5 GB × $0.35/GB-month)_
  - Instant restore history: 10 GB: **$2.00**
    _(10 GB × $0.20/GB-month)_

    **Amount due:** **$23.47**

  - Compute: ~250 CU-hours = 2 CU × 125 hours (about 5.2 billable days): **$26.50**
    _(250 CU-hours × $0.106/CU-hour)_
  - Root branch storage: 40 GB: **$14.00**
    _(40 GB × $0.35/GB-month)_
  - Child branch storage: 10 GB: **$3.50**
    _(10 GB × $0.35/GB-month)_
  - Instant restore history: 20 GB: **$4.00**
    _(20 GB × $0.20/GB-month)_

    **Amount due:** **$48.00**

### Scale plan

  - Compute: ~1,700 CU-hours = 4 CU × 425 hours (about 17.7 billable days): **$377.40**
    _(1,700 CU-hours × $0.222/CU-hour)_
  - Root branch storage: 100 GB: **$35.00**
    _(100 GB × $0.35/GB-month)_
  - Child branch storage: 25 GB: **$8.75**
    _(25 GB × $0.35/GB-month)_
  - Instant restore history: 50 GB: **$10.00**
    _(50 GB × $0.20/GB-month)_

    **Amount due:** **$431.15**

  - Compute: ~2,600 CU-hours = 8 CU × 325 hours (about 13.5 billable days): **$577.20**
    _(2,600 CU-hours × $0.222/CU-hour)_
  - Root branch storage: 150 GB: **$52.50**
    _(150 GB × $0.35/GB-month)_
  - Child branch storage: 40 GB: **$14.00**
    _(40 GB × $0.35/GB-month)_
  - Instant restore history: 75 GB: **$15.00**
    _(75 GB × $0.20/GB-month)_

    **Amount due:** **$658.70**

## Frequently asked questions

Paid plans include a set number of branches per project. Additional branches are billed at **$1.50/branch-month**, prorated hourly (about $0.002/hour).
Example: If your plan includes 10 branches and you run 2 extra branches for 5 hours each, that's 10 branch-hours (~$0.02).

• Launch: Up to 7 days of history, billed at $0.20/GB-month.
• Scale: Up to 30 days of history, billed at $0.20/GB-month.

Yes. Free includes 5 GB per project per month. Launch and Scale include 500 GB per project per month, then $0.09/GB.

Only available on Scale: $0.01/GB, bidirectional, between Neon and private network services.

The Free plan costs $0/month and includes 100 projects, 10 branches per project, 100 CU-hours of compute per project per month, autoscaling up to 2 CU (≈8 GB RAM), 1 GB of Postgres storage per project (up to 20 GB total across all projects), and 5 GB of public network transfer per project per month (each project gets its own 5 GB; there's no account-wide egress total). It also includes a 6-hour instant restore history (up to 1 GB of changes per project), 1 manual snapshot, up to 60,000 Managed Better Auth MAU per project, 1 day of monitoring history, and community support. Scale to zero is always enabled (computes suspend after 5 minutes of inactivity) and can't be disabled. Compute (CU-hours) and network transfer reset each monthly billing period; projects, branches, and storage are continuous limits. For the full row-by-row breakdown, see the [Plan overview](#plan-overview) table.

If you ran out of CU-hours or public network transfer, the compute is suspended until the next billing period, and connections, including `pg_dump`, fail with SQLSTATE `53000`. To restore access sooner, upgrade the organization that contains the project to Launch (**Billing** > **Change plan** in the Neon Console). If the project is in a Vercel-managed organization, you change the plan in Vercel and pay through your Vercel invoice instead. See [Managing & billing](/docs/guides/vercel-managed-integration#managing-and-billing). In a Neon-managed organization, Launch has no minimum monthly fee and invoices under $0.50 are not collected, so if you only restore access or export your data and then downgrade, the round trip usually costs nothing. When you downgrade back to Free, the plan change resets the Free plan's monthly compute and network transfer allowances. If you plan to export your data, do it before you downgrade, because `pg_dump` counts toward network transfer. If you ran out of network transfer, check what's using it so the project doesn't hit the limit again. See [Reduce network transfer costs](/docs/introduction/network-transfer).

Snapshot storage is billed at $0.09/GB-month.
