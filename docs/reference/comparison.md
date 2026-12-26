# Comparison format

The JSON of [`stackweight compare --format json`](cli.md#stackweight-compare), of the comparison
endpoint of the server, and of a [request flow](#request-flow). Money is US dollars a month, written
as decimal text with every digit it has, such as `"211.186232833333181111200000"`. Add the figures as
decimals, not as floating point numbers, and they match exactly. How to make and read a comparison is in
[Compare two versions](../getting-started/compare.md).

```sh
stackweight compare before after --prices aws.jsonl.gz --load load.yaml --format json --out change.json
jq '{delta_usd, summary, steps: [.steps[] | {title, why, usd}]}' change.json
```

```json
{
  "delta_usd": "78.8140000000000000000000",
  "summary": "The largest rise is api-3 (+$79). The system now holds up to 160,000 users, up from 106,666.",
  "steps": [
    {
      "title": "api-3 added",
      "why": "m6i.large server in eu-west-1",
      "usd": "78.8140000000"
    }
  ]
}
```

## Change

| Field | Meaning |
| --- | --- |
| `before`, `after` | The two versions: `total_usd`, `coverage` (the share of the resources that have a price, 0 to 1), `resources`, `unpriced` (names of what has no price, or a part without one), `partly_priced` (those of them that miss only a part), `left_out` (names of what the code asks for that was not read or is not known) and `frameworks` |
| `delta_usd` | `after` less `before` |
| `same_inputs` | True when both sides were priced with the later side's prices and load, so only edits in the code are left |
| `steps` | The causes, in the order they were applied. Their `usd` add up to `delta_usd` exactly |
| `resources` | Every resource that differs. One with only another address now, because a folder joined or it was renamed, has the status `same` and a `before_address` |
| `deployments` | The deployments of either side: `name`, `status`, `framework_before`, `framework_after`, `before_usd`, `after_usd` |
| `scaling` | The parts that scale differently now: `address`, `label`, `text` (`most 8 to 12 instances`), `before` and `after` (as [`Evaluation.scaling`](load-model.md#the-result), `null` where the part does not scale) and `usd_at_most`, what the change adds to a month at the most it may have. Empty without a load definition |
| `scenes` | The load of both sides; empty without a load definition. `day` is the load of each hour as a share of the peak, when the definition has a `time_profile` |
| `match` | How resources were paired: `matched`, `renamed` (matched under another address), `only_before`, `only_after` |
| `summary` | Two or three plain sentences |
| `lost_price` | Names of what had a price before and has none now. The later total leaves their cost out, so `delta_usd` says nothing about the bill unless this list is empty |
| `not_known` | Names of what differs and has no known price. `delta_usd` leaves it out, so a difference of 0 says nothing unless this list is empty |
| `missing_prices` | The services that no price file holds: `provider`, `service` (`null` when there is no file of the provider), `charges` and `fetch`, the command that gets them |
| `grouped` | True when a step may stand for several edits, because there were too many to price one by one |

### Step

| Field | Meaning |
| --- | --- |
| `id` | Unique in the comparison, such as `s3` |
| `kind` | `add`, `remove` or `change`: an edit in the code. `follow`: nobody edited it, it moved because of the edit in `caused_by`. `load`: the load definition or the scenario. `price`: the provider's price list. `priced`: a cost that was always there and has a price for the first time |
| `address` | The resource, the first one when `count` is more than 1, or `null` for a charge of the whole account |
| `label`, `title`, `why` | Its short name, what happened, and the reason in one line |
| `usd` | What the step adds, negative for a saving, `null` when it has no price |
| `attributes` | The settings that were edited: `name`, `before`, `after`, `file`, `line` |
| `file`, `line`, `deployment` | Where it is declared |
| `count` | How many like resources the step stands for |
| `lost_price` | True when part of it has no known price any more. `usd` is then what left the total, not a saving |

### Resource

`address`, `before_address` (set when it was matched under another one), `label`, `type`, `provider`,
`deployment`, `status` (`added`, `removed`, `changed`, or `follows` when only its cost moved),
`before_usd`, `after_usd`, `attributes`, and `steps`, the ids of the steps on it.

### Scene

One scenario, looked at on both sides. `name`, then `before` and `after`, each with:

| Field | Meaning |
| --- | --- |
| `users` | Users the load definition asks for: the [count driver named for people](../definitions.md#drivers) |
| `holds_users` | Users it holds at the peak before the first limit is reached; `null` when no limit is known |
| `first` | The limit that is full first |
| `limits` | Every limit of which at least half a percent is used, the fullest first |
| `hours_over` | Hours of the day over a limit, when the load has a `time_profile` |

A limit has `address`, `label`, `dimension`, `title`, `used` (1 is full, and it can be more), `demand`,
`capacity`, `unit` and `members`, the resources when several share the work.

`fixes` says what each edit did to the load: the `step` it belongs to, `title`, `why`, `address`,
`label`, `helps`, the limits that moved in `before` and `after`, `holds_before`, `holds_after` and `usd`.

## Request flow

`flow` in the output of `stackweight load --follow ACTION --format json`. See
[Follow a request](../getting-started/request-flow.md) for how to use it:

| Field | Meaning |
| --- | --- |
| `action`, `title`, `actions` | The action, its name in words, and every action there is |
| `scale` | How many times today's rate it is worked out for |
| `per_s` | How often the action happens at the peak |
| `inputs` | The drivers its rate reads: `name`, `title`, `value`, `default`, `unit` |
| `hops` | Everything it sets off, each after the hop that set it off |
| `total_usd` | What the hops cost together |
| `calls_per_s` | Everything it sets off, a second, at the peak |
| `waited_ms` | How long the answer takes when nothing queues |
| `answer` | How long its answers take at the peak, queues included: `mean_ms`, `p50_ms`, `p95_ms`, `p99_ms` and more, as in [the load model](load-model.md). `null` when nobody waits, or at another `scale` than 1 |
| `over` | Ids of the hops over their limit, the fullest first |
| `unpriced`, `notes` | What has a part without a price, and what to know about the figures |

A hop:

| Field | Meaning |
| --- | --- |
| `id`, `parent`, `level` | Its place in the flow; `parent` is `null` for the first |
| `kind` | `resource`, or `crossing` for the way to another region or cloud |
| `action` | The action it belongs to |
| `address`, `addresses`, `label`, `deployment`, `provider` | What it uses. Like resources are one hop |
| `calls`, `per_s` | How often for one event of the action, and a second at the peak |
| `detail` | What is done, in a few words |
| `used`, `own_used`, `limit` | Use of its fullest limit with everything counted, the part of that this hop brings, and the limit |
| `adds_ms`, `waits` | Its time, and whether whoever started the action waits for it |
| `usd`, `fixed` | Its part of the bill, `null` when not known, and whether it costs the same however busy it is |
