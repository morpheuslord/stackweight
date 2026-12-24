The Workers Paid plan includes Workers, Pages Functions, Workers KV, Hyperdrive, and Durable Objects usage for a minimum charge of $5 USD per month for an account. The plan includes increased initial usage allotments, with clear charges for usage that exceeds the base plan. There are no additional charges for data transfer (egress) or throughput (bandwidth).

## Control usage costs

## Workers

|              | Requests<sup>1, 2, 3, 4</sup>                                      | Duration                        | CPU time                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------ | ------------------------------------------------------------------ | ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Free**     | 100,000 per day                                                    | No charge for duration          | 10 milliseconds of CPU time per invocation                                                                                                                                                                                                                                                                                                                                                                       |
| **Standard** | 10 million included per month <br /> +$0.30 per additional million | No charge or limit for duration | 30 million CPU milliseconds included per month<br /> +$0.02 per additional million CPU milliseconds<br /><br/> Max of [5 minutes of CPU time](/workers/platform/limits/#account-plan-limits) per invocation (default: 30 seconds)<br /> Max of [15 minutes of CPU time](/workers/platform/limits/#cpu-time) per [Cron Trigger](/workers/configuration/cron-triggers/) invocation for intervals of 1 hour or more |

### Example pricing

#### Example 1

|                  | Monthly Costs | Formula                                                                                                   |
| ---------------- | ------------- | --------------------------------------------------------------------------------------------------------- |
| **Subscription** | $5.00         |                                                                                                           |
| **Requests**     | $1.50         | (15,000,000 requests - 10,000,000 included requests) / 1,000,000 \* $0.30                                 |
| **CPU time**     | $1.50         | ((7 ms of CPU time per request \* 15,000,000 requests) - 30,000,000 included CPU ms) / 1,000,000 \* $0.02 |
| **Total**        | $8.00         |                                                                                                           |

#### Example 2

|                               | Monthly Costs | Formula |
| ----------------------------- | ------------- | ------- |
| **Subscription**              | $5.00         |         |
| **Requests to static assets** | $0            | -       |
| **Requests to Worker**        | $0            | -       |
| **CPU time**                  | $0            | -       |
| **Total**                     | $5.00         |
|                               |

#### Example 3

|                  | Monthly Costs | Formula                                                                                                  |
| ---------------- | ------------- | -------------------------------------------------------------------------------------------------------- |
| **Subscription** | $5.00         |                                                                                                          |
| **Requests**     | $0.00         | -                                                                                                        |
| **CPU time**     | $1.99         | ((180,000 ms of CPU time per request \* 720 requests) - 30,000,000 included CPU ms) / 1,000,000 \* $0.02 |
| **Total**        | $6.99         |                                                                                                          |
|                  |               |                                                                                                          |

#### Example 4

|                  | Monthly Costs | Formula                                                                                                    |
| ---------------- | ------------- | ---------------------------------------------------------------------------------------------------------- |
| **Subscription** | $5.00         |                                                                                                            |
| **Requests**     | $27.00        | (100,000,000 requests - 10,000,000 included requests) / 1,000,000 \* $0.30                                 |
| **CPU time**     | $13.40        | ((7 ms of CPU time per request \* 100,000,000 requests) - 30,000,000 included CPU ms) / 1,000,000 \* $0.02 |
| **Total**        | $45.40        |                                                                                                            |

#### Example 5: Worker with caching

|                  | Monthly Costs | Formula                                                                                                   |
| ---------------- | ------------- | --------------------------------------------------------------------------------------------------------- |
| **Subscription** | $5.00         |                                                                                                           |
| **Requests**     | $27.00        | (100,000,000 requests - 10,000,000 included requests) / 1,000,000 \* $0.30                                |
| **CPU time**     | $2.20         | ((7 ms of CPU time per request \* 20,000,000 requests) - 30,000,000 included CPU ms) / 1,000,000 \* $0.02 |
| **Total**        | $34.20        |                                                                                                           |

### How to switch usage models

## Workers Logs

## Workers Trace Events Logpush

|                       | Paid plan                          |
| --------------------- | ---------------------------------- |
| Requests <sup>1</sup> | 10 million / month, +$0.05/million |

## Workers KV

## Hyperdrive

## Queues

## Workflows

## D1

## Durable Objects

## Vectorize

## R2

[R2 Standard storage pricing is increasing](/changelog/post/2026-12-08-r2-pricing-update/) to $0.0185 / GB-month on January 1, 2027. Existing pay-as-you-go subscriptions move to the new rate on March 15, 2027.

|                                    | Free                        | Standard storage         | Infrequent Access storage |
| ---------------------------------- | --------------------------- | ------------------------ | ------------------------- |
| Storage                            | 10 GB-month / month         | $0.0185 / GB-month       | $0.01 / GB-month          |
| Class A Operations                 | 1 million requests / month  | $4.50 / million requests | $9.00 / million requests  |
| Class B Operations                 | 10 million requests / month | $0.36 / million requests | $0.90 / million requests  |
| Data Retrieval (processing)        | None                        | None                     | $0.01 / GB                |
| Egress (data transfer to Internet) | Free                        | Free                     | Free                      |

## Containers

Containers are billed for every 10ms that they are actively running at the following rates, with included monthly usage as part of the $5 USD per month [Workers Paid plan](/workers/platform/pricing/):

|                  | Memory                                                                  | CPU                                                                | Disk                                                           |
| ---------------- | ----------------------------------------------------------------------- | ------------------------------------------------------------------ | -------------------------------------------------------------- |
| **Free**         | N/A                                                                     | N/A                                                                | N/A                                                            |
| **Workers Paid** | 25 GiB-hours/month included <br/> +$0.0000025 per additional GiB-second | 375 vCPU-minutes/month <br/>+ $0.000020 per additional vCPU-second | 200 GB-hours/month <br/> +$0.00000007 per additional GB-second |

### Network Egress

| Region                 | Price per GB | Included Allotment per month |
| ---------------------- | ------------ | ---------------------------- |
| North America & Europe | $0.025       | 1 TB                         |
| Oceania, Korea, Taiwan | $0.05        | 500 GB                       |
| Everywhere Else        | $0.04        | 500 GB                       |

## Service bindings

## Fine Print
