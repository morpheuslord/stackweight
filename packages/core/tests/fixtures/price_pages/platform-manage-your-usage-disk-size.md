## What you are charged for

## How charges are calculated

### Usage on your invoice

## Pricing

### General purpose disks (gp3)

<Price price="0.000171" /> per GB-Hr (<Price price="0.125" /> per GB per month). The primary

| Plan       | Included Disk Size | Over-Usage per GB per month | Over-Usage per GB-Hr       |
| ---------- | ------------------ | --------------------------- | -------------------------- |
| Pro        | 8 GB               | <Price price="0.125" />     | <Price price="0.000171" /> |
| Team       | 8 GB               | <Price price="0.125" />     | <Price price="0.000171" /> |
| Enterprise | Custom             | Custom                      | Custom                     |

### High performance disks (io2)

<Price price="0.000267" /> per GB-Hr (<Price price="0.195" /> per GB per month). Unlike general

| Plan       | Included Disk size | Usage per GB per month  | Usage per GB-Hr            |
| ---------- | ------------------ | ----------------------- | -------------------------- |
| Pro        | 0 GB               | <Price price="0.195" /> | <Price price="0.000267" /> |
| Team       | 0 GB               | <Price price="0.195" /> | <Price price="0.000267" /> |
| Enterprise | Custom             | Custom                  | Custom                     |

## Billing examples

### Gp3

| Line Item                     | Units     | Costs                       |
| ----------------------------- | --------- | --------------------------- |
| Pro Plan                      | 1         | <Price price="25" />        |
|                               |           |                             |
| Compute Hours Small Project 1 | 730 hours | <Price price="15" />        |
| Disk Size Project 1           | 8 GB      | <Price price="0" />         |
|                               |           |                             |
| Compute Hours Small Project 2 | 730 hours | <Price price="15" />        |
| Disk Size Project 2           | 8 GB      | <Price price="0" />         |
|                               |           |                             |
| Compute Hours Small Project 3 | 730 hours | <Price price="15" />        |
| Disk Size Project 3           | 50 GB     | <Price price="5.24" />      |
|                               |           |                             |
| **Subtotal**                  |           | **<Price price="75.24" />** |
| Compute Credits               |           | -<Price price="10" />       |
| **Total**                     |           | **<Price price="65.24" />** |

### Io2

| Line Item                     | Units     | Costs                       |
| ----------------------------- | --------- | --------------------------- |
| Pro Plan                      | 1         | <Price price="25" />        |
|                               |           |                             |
| Compute Hours Small Project 1 | 730 hours | <Price price="15" />        |
| Disk Size Project 1           | 8 GB      | <Price price="1.56" />      |
|                               |           |                             |
| Compute Hours Small Project 2 | 730 hours | <Price price="15" />        |
| Disk Size Project 2           | 8 GB      | <Price price="1.56" />      |
|                               |           |                             |
| Compute Hours Small Project 3 | 730 hours | <Price price="15" />        |
| Disk Size Project 3           | 50 GB     | <Price price="9.75" />      |
|                               |           |                             |
| **Subtotal**                  |           | **<Price price="82.87" />** |
| Compute Credits               |           | -<Price price="10" />       |
| **Total**                     |           | **<Price price="72.87" />** |

## View usage

### Disk size distribution

## Reduce Disk size

## Exceeding Quotas

<$Partial path="billing/exceeding_usage_quotas.mdx" />
