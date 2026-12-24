## What you are charged for

## How charges are calculated

### Example

| Time Window                                 | Compute Size | Hours Billed | Description         |
| ------------------------------------------- | ------------ | ------------ | ------------------- |
| January 1, 00:00 AM - January 10, 4:00 PM   | Micro        | 232          |                     |
| January 10, 04:00 PM - January 10, 4:30 PM  | Micro        | 1            | full hour is billed |
| January 10, 04:30 PM - January 10, 5:00 PM  | Small        | 1            | full hour is billed |
| January 10, 05:00 PM - January 31, 23:59 PM | Small        | 511          |                     |

### Usage on your invoice

## Compute Credits

Paid plans include <Price price="10" /> in Compute Credits, which cover one project running on Nano or Micro Compute size or portions of other Compute sizes. Compute Credits are applied to your Compute costs and are provided to an organization each month. They reset monthly and do not accumulate.

## Pricing

| Compute Size          | Hourly Price USD          | Monthly Price USD                                                                                       |
| --------------------- | ------------------------- | ------------------------------------------------------------------------------------------------------- |
| Nano (Free Plan) [^1] | <Price price="0" />       | <Price price="0" />                                                                                     |
| Micro                 | <Price price="0.01344" /> | ~<Price price="10" />                                                                                   |
| Small                 | <Price price="0.0206" />  | ~<Price price="15" />                                                                                   |
| Medium                | <Price price="0.0822" />  | ~<Price price="60" />                                                                                   |
| Large                 | <Price price="0.1517" />  | ~<Price price="111" />                                                                                  |
| XL                    | <Price price="0.2877" />  | ~<Price price="210" />                                                                                  |
| 2XL                   | <Price price="0.562" />   | ~<Price price="410" />                                                                                  |
| 4XL                   | <Price price="1.32" />    | ~<Price price="960" />                                                                                  |
| 8XL                   | <Price price="2.562" />   | ~<Price price="1,870" />                                                                                |
| 12XL                  | <Price price="3.836" />   | ~<Price price="2,800"/>                                                                                 |
| 16XL                  | <Price price="5.12" />    | ~<Price price="3,730"/>                                                                                 |
| >16XL                 | -                         | [Contact Us](/dashboard/support/new?category=sales&subject=Enquiry%20about%20larger%20instance%20sizes) |

## Billing examples

### One project

| Line Item                     | Hours | Costs                    |
| ----------------------------- | ----- | ------------------------ |
| Pro Plan                      | -     | <Price price="25"/>      |
| Compute Hours Small Project 1 | 730   | <Price price="15" />     |
| **Subtotal**                  |       | **<Price price="40" />** |
| Compute Credits               |       | -<Price price="10" />    |
| **Total**                     |       | **<Price price="30" />** |

### Multiple projects

| Line Item                     | Hours | Costs                    |
| ----------------------------- | ----- | ------------------------ |
| Pro Plan                      | -     | <Price price="25" />     |
| Compute Hours Small Project 1 | 730   | <Price price="15" />     |
| Compute Hours Small Project 2 | 730   | <Price price="15" />     |
| Compute Hours Small Project 3 | 730   | <Price price="15" />     |
| **Subtotal**                  |       | **<Price price="70" />** |
| Compute Credits               |       | -<Price price="10" />    |
| **Total**                     |       | **<Price price="60" />** |

### One project on different Compute sizes

| Line Item                     | Hours | Costs                       |
| ----------------------------- | ----- | --------------------------- |
| Pro Plan                      | -     | <Price price="25" />        |
| Compute Hours Micro Project 1 | 230   | <Price price="3.09" />      |
| Compute Hours Small Project 1 | 500   | <Price price="10.30" />     |
| **Subtotal**                  |       | **<Price price="38.39" />** |
| Compute Credits               |       | -<Price price="10" />       |
| **Total**                     |       | **<Price price="28.39" />** |

### Projects not running for full month

| Line Item                     | Hours | Costs                       |
| ----------------------------- | ----- | --------------------------- |
| Pro Plan                      | -     | <Price price="25" />        |
| Compute Hours Small Project 1 | 730   | <Price price="15" />        |
| Compute Hours Micro Project 2 | 20    | <Price price="0.27" />      |
| Compute Hours Micro Project 3 | 70    | <Price price="0.94" />      |
| **Subtotal**                  |       | **<Price price="41.21" />** |
| Compute Credits               |       | -<Price price="10" />       |
| **Total**                     |       | **<Price price="31.21" />** |

## View usage

## Optimize usage

## FAQ

### Do Compute Credits apply to line items other than Compute?
