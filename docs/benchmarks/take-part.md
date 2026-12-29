# Compare with your own bill

The [benchmarks](index.md) compare Stackweight with price pages, published bills and simulators. What is missing are
real stacks with their real bills. If you run one, you can help with an hour and a few totals.

You share what each service cost in a month and what Stackweight said. You share no code, no account number, no names
and no bill. An issue on GitHub is public, so leave it if your totals are confidential.

## Costs

1. Choose a whole month in which the stack didn't change much.
2. [Get the prices](../getting-started/estimate.md#price-snapshots) for your regions.
3. Take the usage figures for that month from the bill or from monitoring, and put them in a
   [usage file](../getting-started/estimate.md). The closer they are, the more the comparison says.
4. Let the command write the lines, one for each service:

    ```bash
    stackweight report bill shop --prices aws.jsonl.gz --usage november.yaml
    ```

5. Open the [form](https://github.com/morpheuslord/stackweight/issues/new?template=bill_comparison.yml) from the address it
   prints, and write what the bill says behind each figure. Take the amounts before tax. Say whether the bill has
   discounts.

```text
AmazonRDS, 198.00, 197.62
AmazonEC2, 412.50, 431.10
```

## Load

If you know what your system does under load, add that too: the busiest second, the response time there, or the load at
which something broke in a load test. One measure on each line: its name, what
[Stackweight says](../getting-started/load.md), what you measured.

```text
requests a second at the peak, 240, 225
95th percentile response time in ms, 180, 210
```

## What happens to it

A program reads the lines and answers with a table, the largest difference first. It labels the issue `bill comparison`, or
`bill comparison: needs more` when something can't be read. It doesn't judge the result.

A maintainer then looks at the largest differences. Often one price is behind them:
[a report of that price](../catalog/report-a-price.md) is the quickest way to a fix. A comparison that can be used goes on the
benchmarks page as totals, with the month and the size of the stack, and without your name unless you ask for it.
