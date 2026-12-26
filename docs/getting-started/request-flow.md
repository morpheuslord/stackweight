# Follow a request

One tap in an app sets off a chain: the API stores a file and puts a message on a queue, a function
in another deployment picks it up, reads, writes, and sends a copy to another cloud. Stackweight
follows the chain to its end, however many deployments and clouds it crosses, and says for each hop
what it costs, how full it is, how long it takes and whether the user waits for it.

You need a stack, its prices and a [load definition](load.md#your-own-stack). Then name one of the
definition's actions with `--follow`:

```sh
stackweight load infra --prices aws.jsonl.gz --definitions load.yaml --follow view_page
```

A name that isn't there ends with exit code 1 and a list of the names there are.

## Try it

The photo shop is in the repository: an API that stores photos, a function in a second deployment that
makes small sizes of them, and an archive on another cloud. Its prices are made up. Run this from
[a clone](install.md#from-a-clone):

```sh
for cloud in aws azure; do
  uv run stackweight prices import \
    packages/core/tests/fixtures/pricing/snapshots/photo_shop_$cloud.rows.jsonl \
    --out $cloud.jsonl.gz --source "fixture: made-up prices"
done

SHOP=packages/core/tests/fixtures/systems/photo_shop
uv run stackweight load $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --definitions $SHOP/load.yaml --copy staging --follow share_photo
```

```text
Share photo: 13.9 a second at the peak, $2,638 a month
WHERE                                       WHAT                                                         CALLS  PER S    TIME  WAITED FOR  FULL  A MONTH
api [base]                                  works 25 ms on it                                                1   13.9   25 ms  yes          50%    $5.93
  media [base]                              stores a file of 2 MB                                            1   13.9   50 ms  yes           4%      $63
  shop-primary [base]                       writes 1 KB to it                                                1   13.9    5 ms  yes            -      $13
  events [base]                             sends a message of 1 KB                                          1   13.9   10 ms  yes            -      $15
    resize [photos]                         works 600 ms on it                                               1   13.9  600 ms  no            1%     $138
      media [base]                          fetches a file of 2 MB                                           1   13.9   30 ms  no            4%      $50
      media [base]                          small sizes: stores a file of 80 KB                              3   41.7  150 ms  no            4%     $149
      AWS ap-south-1 to Azure centralindia  assumed from the distance: about 120 km from Mumbai to Pune      1   13.9  4.1 ms  no             -   $2,086
        photos [archive]                    archive: stores a file of 2 MB                                   1   13.9   50 ms  no             -     $119
The answer takes 90 ms when nothing queues.
With a part that has no price: api-1, api-2, photos, resize, shop-primary
```

Each line stands under the one that set it off. The user waits for the first four lines, 90 ms. The
rest goes on by itself. Most of what sharing photos costs is not in the servers, but in sending the
photos to the other cloud.

`CALLS` is per shared photo, `PER S` at the peak. `FULL` is the share of its fullest limit that the
resource uses with everything counted, not only this action. `A MONTH` is this action's part of the
bill; the column adds up to the total in the first line. A dash means not known.

`--copy staging` leaves out the shop's test copy: see
[Several deployments](deployments.md#live-or-a-copy).

### At a higher rate

`--times 40` shows the same at forty times today's rate:

```sh
uv run stackweight load $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --definitions $SHOP/load.yaml --copy staging --follow share_photo --times 40
```

```text
Share photo at 40 times today's rate: 556 a second at the peak, $104,992 a month
...
Over its limit: api
...
Worked out from today's figures: what is paid by volume follows the scale at today's price per unit.
```

What is paid by the hour stays the same and what is paid by volume follows, at today's price per
unit. For exact figures, change the driver in the load definition and run it again.

## Hand work on: `then`

An action says what it sets off with `then`:

```yaml
actions:
  share_photo:
    rate: "drivers.photos_per_user * drivers.users"
    request:
      at: "aws_instance.api[*]"
      steps:
        - do: queue_message
          to: aws_sqs_queue.events
          send: 1KB
          then:
            - {action: resize_photo}

  resize_photo:
    runs_on: aws_lambda_function.resize
    request:
      steps:
        - {do: compute, time: 600ms}
```

`resize_photo` has no `rate`: it runs as often as it is handed work. `then` goes on a step, when that
step is what starts the other action, or on the action itself:

```yaml
actions:
  resize_photo:
    runs_on: aws_lambda_function.resize
    request:
      steps:
        - {do: compute, time: 600ms}
    then:
      - action: tell_followers
        times: 25          # pieces of work for each event
        share: 0.5         # only half of the events hand any over
        batch: 5           # pieces done in one run
        through: aws_sqs_queue.fanout
        message: 2KB
        wait: false        # true when the request waits until it is done

  tell_followers:
    runs_on: aws_lambda_function.notify
    request:
      steps:
        - {do: compute, time: 20ms}
```

| Key | Meaning | If left out |
| --- | --- | --- |
| `action` | The action it sets off. It needs `runs_on`. | required |
| `times` | Pieces of work for each event | 1 |
| `share` | The part of events that hand any over | 1 |
| `batch` | Pieces of work done in one run | 1 |
| `through` | What carries the work: a queue, a topic, a stream. Its messages are counted. | on a step, what the step uses |
| `message` | Bytes of one message | 1 KiB, assumed |
| `wait` | The request waits for the work, so its time is part of the answer's | no |

The target runs `times` x `share` / `batch` times for each event, here 25 x 0.5 / 5 = 2.5 times, and
what it sets off follows from that, to any depth. An action may be handed work by several others and
have a `rate` as well; it all adds up. When some of the work comes through a queue and some directly,
every run is counted as taken from the queue.

A chain that comes back to where it began has no end, so it is refused:

```text
error: definitions actions.tell_followers.then[0]: actions hand work around in a circle: resize_photo -> tell_followers -> resize_photo
```

## What the code already says

Leave out both `rate` and `then`, and Stackweight looks at what starts the resource the action runs
on:

| In the code | What starts the action |
| --- | --- |
| A Lambda event source mapping | messages on the queue or stream |
| A bucket notification | files put in the bucket |
| A topic subscription, also on to a queue | notifications sent to the topic |
| An EventBridge rule, a schedule, a Cloud Scheduler job | the schedule: `rate(5 minutes)`, `cron(0 2 * * ? *)` |
| EventBridge Pipes, Event Grid, Pub/Sub, Eventarc | events from the source |

The photo shop's function has an event source mapping, so the shop gives the same result without its
`then`. The flow says so in its last line:

```text
Resize photo is started by the code: aws_sqs_queue.events starts aws_lambda_function.resize, assumed one message a run.
```

`stackweight` also prints a warning that the action has no rate. It is there because the file alone doesn't
say what starts the action, and means nothing when the flow has the line above.

Two things are assumed: one message a run, unless the code makes the function wait for a full batch,
and that every event gets through a filter. Write `then` with a `batch` or a `share` to give your own.

A schedule that cannot be read is not guessed: the action gets no load and a warning.

## In JSON

`--follow` with `--format json` adds `flow` to the report. This lists each hop with what it costs:

```sh
uv run stackweight load $SHOP --prices aws.jsonl.gz --prices azure.jsonl.gz \
  --definitions $SHOP/load.yaml --copy staging --follow share_photo --format json --out flow.json
jq -r '.flow.hops[] | [.level, .label, .usd] | @tsv' flow.json
```

The fields are listed in [Comparison format](../reference/comparison.md#request-flow).

## In the web app

The **Load** tab of a project draws the same flow and lets you move the rate: see
[Request flow](history.md#request-flow).

## Next

- [Load definitions](../definitions.md#requests): every setting of a request
- [Several deployments, one system](deployments.md)
- [Evaluate load and bottlenecks](load.md): what is full first, and what a spike does
