## R2 pricing

R2 Standard storage pricing is changing from $0.015 / GB-month to $0.0185 / GB-month:

- **New pay-as-you-go subscriptions:** If you subscribe or re-subscribe on or after January 1, 2027, you pay $0.0185 / GB-month from the start.
- **Existing pay-as-you-go subscriptions:** If your subscription started before January 1, 2027, you keep the $0.015 / GB-month rate until March 15, 2027, then pay $0.0185 / GB-month.

|                                    | Standard storage         | Infrequent Access storage |
| ---------------------------------- | ------------------------ | ------------------------- |
| Storage                            | $0.0185 / GB-month       | $0.01 / GB-month          |
| Class A Operations                 | $4.50 / million requests | $9.00 / million requests  |
| Class B Operations                 | $0.36 / million requests | $0.90 / million requests  |
| Data Retrieval (processing)        | None                     | $0.01 / GB                |
| Egress (data transfer to Internet) | Free [^1]                | Free [^1]                 |
| Bandwidth | Default: up to 100 Gbps upload and 100 Gbps download per account [^2] | Default: up to 100 Gbps upload and 100 Gbps download per account [^2] |
| Buckets per account | First 100,000 included + $0.10 per additional bucket per month | First 100,000 included + $0.10 per additional bucket per month |

### Free tier

|                                    | Free                        |
| ---------------------------------- | --------------------------- |
| Storage                            | 10 GB-month / month         |
| Class A Operations                 | 1 million requests / month  |
| Class B Operations                 | 10 million requests / month |
| Egress (data transfer to Internet) | Free [^1]                   |

### Storage usage

### Class A operations

### Class B operations

### Free operations

### Bandwidth

### Data retrieval

### Minimum storage duration

| Storage class             | Minimum storage duration |
| ------------------------- | ------------------------ |
| Standard storage          | None                     |
| Infrequent Access storage | 30 days                  |

## Basin Catalog pricing

## Data migration pricing

### Super Slurper

### Sippy

## Pricing calculator

## R2 billing examples

[R2 Standard storage pricing is increasing](/changelog/post/2026-12-08-r2-pricing-update/) to $0.0185 / GB-month on January 1, 2027, and these examples use the new rate. Existing pay-as-you-go subscriptions move to the new rate on March 15, 2027.

### Standard storage example

|                             | Usage                                                         | Free Tier    | Billable Quantity | Price      |
| --------------------------- | ------------------------------------------------------------- | ------------ | ----------------- | ---------- |
| Storage                     | (1,000 objects) \* (1 GB per object) = 1,000 GB-months        | 10 GB-months | 990 GB-months     | $18.32     |
| Class A Operations          | (1,000 objects) \* (1 write per object) = 1,000 writes        | 1 million    | 0                 | $0.00      |
| Class B Operations          | (1,000 objects) \* (1,000 reads per object) = 1 million reads | 10 million   | 0                 | $0.00      |
| Data retrieval (processing) | (1,000 objects) \* (1 GB per object) = 1,000 GB               | NA           | None              | $0.00      |
| **TOTAL**                   |                                                               |              |                   | **$18.32** |

### Infrequent access example

|                             | Usage                                                         | Free Tier | Billable Quantity | Price      |
| --------------------------- | ------------------------------------------------------------- | --------- | ----------------- | ---------- |
| Storage                     | (1,000 objects) \* (1 GB per object) = 1,000 GB-months        | NA        | 1,000 GB-months   | $10.00     |
| Class A Operations          | (1,000 objects) \* (1 write per object) = 1,000 writes        | NA        | 1,000             | $9.00      |
| Class B Operations          | (1,000 objects) \* (1,000 reads per object) = 1 million reads | NA        | 1 million         | $0.90      |
| Data retrieval (processing) | (1,000 objects) \* (1 GB per object) = 1,000 GB               | NA        | 1,000 GB          | $10.00     |
| **TOTAL**                   |                                                               |           |                   | **$29.90** |

### Asset hosting

|                    | Usage                                   | Free Tier    | Billable Quantity | Price       |
| ------------------ | --------------------------------------- | ------------ | ----------------- | ----------- |
| Storage            | (100,000 objects) \* (100KB per object) | 10 GB-months | 0 GB-months       | $0.00       |
| Class A Operations | (100,000 writes)                        | 1 million    | 0                 | $0.00       |
| Class B Operations | (10,000,000 reads per day) \* (30 days) | 10 million   | 290,000,000       | $104.40     |
| **TOTAL**          |                                         |              |                   | **$104.40** |

## Cloudflare billing policy

## Frequently asked questions

### Will I be charged for failed requests to my R2 bucket?
