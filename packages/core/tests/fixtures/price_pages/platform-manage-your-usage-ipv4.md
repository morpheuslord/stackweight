## What you are charged for

## How charges are calculated

### Example

| Time Window                                 | IPv4 add-on | Hours Billed | Description         |
| ------------------------------------------- | ----------- | ------------ | ------------------- |
| January 1, 00:00 AM - January 10, 4:00 PM   | Disabled    | 0            |                     |
| January 10, 04:00 PM - January 10, 4:30 PM  | Disabled    | 0            |                     |
| January 10, 04:30 PM - January 10, 5:00 PM  | Enabled     | 1            | full hour is billed |
| January 10, 05:00 PM - January 31, 23:59 PM | Enabled     | 511          |                     |

### Usage on your invoice

## Pricing

<Price price="0.0055" /> per hour (<Price price="4" /> per month).

## Billing examples

### One project

| Line Item                     | Hours | Costs                    |
| ----------------------------- | ----- | ------------------------ |
| Pro Plan                      | -     | <Price price="25" />     |
| Compute Hours Small Project 1 | 730   | <Price price="15" />     |
| IPv4 Hours                    | 730   | <Price price="4" />      |
| **Subtotal**                  |       | **<Price price="44" />** |
| Compute Credits               |       | -<Price price="10" />    |
| **Total**                     |       | **<Price price="34" />** |

### Multiple projects

| Line Item                     | Hours | Costs                    |
| ----------------------------- | ----- | ------------------------ |
| Pro Plan                      | -     | <Price price="25" />     |
|                               |       |                          |
| Compute Hours Small Project 1 | 730   | <Price price="15" />     |
| IPv4 Hours Project 1          | 730   | <Price price="4" />      |
|                               |       |                          |
| Compute Hours Small Project 2 | 730   | <Price price="15" />     |
| IPv4 Hours Project 2          | 730   | <Price price="4" />      |
|                               |       |                          |
| Compute Hours Small Project 3 | 730   | <Price price="15" />     |
| IPv4 Hours Project 3          | 730   | <Price price="4" />      |
|                               |       |                          |
| **Subtotal**                  |       | **<Price price="82" />** |
| Compute Credits               |       | -<Price price="10" />    |
| **Total**                     |       | **<Price price="72" />** |

### One project with Read Replicas

| Line Item                     | Hours | Costs                    |
| ----------------------------- | ----- | ------------------------ |
| Pro Plan                      | -     | <Price price="25" />     |
|                               |       |                          |
| Compute Hours Small Project 1 | 730   | <Price price="15" />     |
| IPv4 Hours Project 1          | 730   | <Price price="4" />      |
|                               |       |                          |
| Compute Hours Small Replica 1 | 730   | <Price price="15" />     |
| IPv4 Hours Replica 1          | 730   | <Price price="4" />      |
|                               |       |                          |
| Compute Hours Small Replica 2 | 730   | <Price price="15" />     |
| IPv4 Hours Replica 2          | 730   | <Price price="4" />      |
|                               |       |                          |
| **Subtotal**                  |       | **<Price price="82" />** |
| Compute Credits               |       | -<Price price="10" />    |
| **Total**                     |       | **<Price price="72" />** |

### Add-on disabled after a day

| Line Item                     | Hours | Costs                       |
| ----------------------------- | ----- | --------------------------- |
| Pro Plan                      | -     | <Price price="25" />        |
|                               |       |                             |
| Compute Hours Small Project 1 | 730   | <Price price="15" />        |
| IPv4 Hours Project 1          | 24    | <Price price="0.13" />      |
|                               |       |                             |
| **Subtotal**                  |       | **<Price price="40.13" />** |
| Compute Credits               |       | -<Price price="10" />       |
| **Total**                     |       | **<Price price="30.13" />** |

## Optimize usage
