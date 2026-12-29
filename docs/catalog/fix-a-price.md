# Fix a price

A fix has two parts: the change itself, and a file that proves it and stays as a test.

**The change is never a price.** No price is shipped with Stackweight: each one is read from the provider's list. So a
wrong price has one of three causes, and the fix holds for everybody:

| `kind` | What was wrong | Where the fix goes |
| --- | --- | --- |
| `match` | The wrong row of the price list was found, or none | `price` filters of the [cost model](../reference/catalog.md) |
| `unit` | The right price, for the wrong amount: GB for GiB, a thousand for one | `quantity` or `unit_bytes` of the cost model |
| `model` | A charge is missing, is too many, or the provider counts it another way | A component of the cost model, a hidden-cost rule, or the engine |

## From a report to a fix

1. Take the correction file from the comment on the report, or write it from the report yourself:

    ```bash
    uv run stackweight report check report.md --fix packages/core/tests/corrections/aws-alarm-high-resolution.yaml
    ```

2. Complete the file: what the page says, the right amount, and only the rows that are needed.

3. Run it. It fails, because the price is still wrong:

    ```bash
    uv run stackweight report fix packages/core/tests/corrections/aws-alarm-high-resolution.yaml
    ```

4. Change the cost model. [Contributing to the catalog](CONTRIBUTING-CATALOG.md) shows how one is built.

5. Run it again, now with the provider's whole list of today:

    ```bash
    uv run stackweight report fix packages/core/tests/corrections/aws-alarm-high-resolution.yaml --official
    uv run stackweight catalog validate
    uv run pytest packages/core/tests/catalog packages/core/tests/realism packages/core/tests/reports
    ```

6. Open the pull request with the template for price fixes: on the page where GitHub compares your branch with `main`,
   add `?expand=1&template=price_fix.md` to the end of the address.

## The correction file

One file for each price, in `packages/core/tests/corrections/`, named after the provider and the charge.

```yaml
report: 123
kind: match
source: https://aws.amazon.com/cloudwatch/pricing/
read: 2026-12-29
says: A high resolution alarm costs 0.30 dollars a month in Ireland.
region: eu-west-1
stack:
  aws_cloudwatch_metric_alarm.this: {period: 10}
charge: high_resolution_alarm
before: 0.10
after: 0.30
prices:
  - service: AmazonCloudWatch
    sku: NMPYB5JQS73AVJ2X.JRTCKXETXF
    region: eu-west-1
    unit: Alarms
    usd_per_unit: 0.30
    term: on_demand
    attributes:
      productFamily: Alarm
      usagetype: EU-CW:HighResAlarmMonitorUsage
```

| Field | Needed | Meaning |
| --- | --- | --- |
| `report` | no | Number of the issue |
| `kind` | yes | `match`, `unit` or `model` |
| `source` | yes | The provider's own page with the price or the rule |
| `read` | yes | The day you read it |
| `says` | yes | What the page says, in your own words, in one or two sentences |
| `region` | for clouds | The region, as the provider names it |
| `stack` | yes | Settings by address, with Terraform's names. `{ref: aws_x.other}` refers to another resource in it |
| `usage` | no | Monthly usage figures by address |
| `adjustments` | no | [Project settings](../getting-started/estimate.md), such as `month_hours`. Free allowances are off unless you switch them on |
| `charge` | no | The charge that was wrong. Without it, all of them together |
| `before` | yes | Dollars a month that came out before the fix. `null` when there was no price |
| `after` | yes | Dollars a month that are right |
| `prices` | yes | Rows copied from the official list, enough for the case |

Two amounts count as the same when they are within half a percent, or a cent.

The rows are there so that the test needs no network, and so that it still means something when the provider changes a
price. They are never used for an estimate.

## What is checked on the pull request

The **Price fix** workflow runs on every pull request that adds or changes a correction file:

- **without your change**, `main` has to give the amount in `before`: that shows that something was wrong;
- **with your change**, the rows in the file have to give the amount in `after`;
- **with the whole official list of today**, the same amount has to come out, and each row has to be in the list with
  the price you wrote. A filter that also finds a wrong row fails here.

It runs with a read-only token and no secrets. A maintainer reads the provider's page and the change before it is
merged. Corrections for Google Cloud can't be compared with the list on GitHub, because the list needs a key: the workflow
fails at that step and a maintainer runs it by hand.

If a price can only be right as a fixed figure, because the provider publishes it nowhere a program can read, don't
write it into the catalog. Say so in the report: it needs a decision first.
