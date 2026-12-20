# Fixture price rows

`aws_dating_app.rows.jsonl` holds made-up AWS prices for the `aws_dating_app` test stack.
They are not real provider prices and must never be used for a real estimate. Every SKU
starts with `FIXTURE-`.

Each line is one price row in the snapshot row format. Turn the file into a snapshot with:

```sh
stackweight prices import aws_dating_app.rows.jsonl --out aws-fixture.jsonl.gz \
  --source "fixture: made-up prices for tests"
```

The golden estimate test builds the snapshot with a fixed creation time, so its snapshot id
stays the same from run to run.
