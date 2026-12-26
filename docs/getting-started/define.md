# Fill in what the code can't tell

Your code says what you run. It can't say how many people use it, how often a job runs or what a
cluster is made of. `stackweight define` asks you just that, one question at a time, and writes the
answers to a load file. You don't have to learn the format first.

It never asks what the code already answers. When you add something new, run it again: it asks about the
new part only, and leaves the rest of the file as you wrote it.

## In a project

A project is a folder with `.stackweight` in it, which the first `stackweight scan` makes. The scan tells you
when something is missing. Here a team added a service on Kubernetes, `feed`, to a photo shop:

```console
$ stackweight scan
photo-shop, 5 deployments read together
  base      Terraform    AWS                ./infra        5   new
  archive   Terraform    Azure              ./archive      2   new
  photos    Terraform    AWS                ./photos       2   new
  staging   Terraform    AWS                ./staging      4   new, a copy of base
  feed      Kubernetes   no cluster named   ./k8s/feed     1   new

  Linked   feed uses events and shop-primary, both in base
  Linked   photos uses events, in base
  Clouds   photos to archive crosses from AWS to Azure, +4 ms, not priced

  Holds   not known: the size of api-1 and api-2 comes with a price, which is missing

There is no price: give price files with --prices, or connect a server.
Nothing is saved yet. 2 things to fill in: what feed runs on and how busy feed is.   Next: stackweight define
```

Then answer. Press Enter to take what is in the brackets:

```console
$ stackweight define
What does feed run on?
  1  Amazon EKS
  2  Azure AKS
  3  Google GKE
  4  A cluster of our own
[1] 
Which region is feed in? [ap-south-1]
  
What kind of machine are its nodes? [m7i.large]
  
How does work reach feed?
  From events, when a photo is shared
How many times does feed run for each photo? [1]
  25

Share a photo now goes on like this, for 200,000 users:
  api            base      13.9 /s         -
  media          base      41.7 /s        4%
  shop-primary   base       347 /s         -
  events         base      13.9 /s         -
  resize         photos    13.9 /s        1%
  photos         archive   13.9 /s         -
  feed           feed       347 /s     1157%

The times and sizes of run_feed are starting figures. Set your own, in .stackweight/load.

Over its limit: feed (1157%).   Next: stackweight push
```

The scan already saw that `feed` reads the queue `events`, and that sharing a photo fills it. So it told you
that instead of asking.

The table follows one thing a user does through the system. The columns are the part, its deployment, how
often it is reached at an average time, and how full it is at the busiest time. A dash means that
nothing in the code gives it a limit. Here 25 runs for each photo are far too much for `feed` as it stands.

Nothing is recorded until you [push](agent.md).

## What it may ask

| Question | Why it matters |
| --- | --- |
| How many people use it? | Everything else is counted for each of them. |
| How many times busier than average is the busiest hour? | Limits are reached at the busiest time. The price follows the average. |
| How does work reach a server or a function? | From people, from something else in the system, or on a schedule. |
| How many requests does each person send in a day? | Your access log has it: the requests of a day divided by the people who came. |
| How many times does it run for each event? | One photo can make three small sizes, or 25 messages. |
| What does it use? | Only asked when the code shows no link. |
| How much is kept in a bucket or a table? | Storage is paid by the gigabyte. You may leave it open; it then stays without a price. |
| What does a Kubernetes deployment run on? | Manifests name no cloud. Without one, no node has a price. |

Type `?` at any question to see why it is asked:

```console
How many people use it? [1,000]
  ?
  Everything else is counted for each of them, and the price and the limits are worked out for this many. You can look at any other number later.
```

You can write `200000`, `200,000`, `200k` or `1.5m`. A rate can be `50`, `3 an hour` or `every 5 minutes`.

## Starting figures

Nobody knows by heart how many milliseconds a request takes. So each new action starts with usual figures:
10 ms of work for a request, 50 ms for a job in the background, a call to each database it uses, a reply of 10 KB. They are
**not measured**. The command says so, and so does a comment in the file:

```yaml
  # Starting figures, not measured. Set the times and sizes you see in production.
  run_feed:
    runs_on: kubernetes.kubernetes_deployment.shop/feed
    request:
      steps:
        - {do: compute, time: 50ms}
        - {do: db_read, to: "infra:aws_db_instance.primary"}
        - {do: db_write, to: "infra:aws_db_instance.primary"}
```

Change them as soon as you have better ones. The limits and response times are only as good as these.
[Load definitions](../definitions.md) explains every field.

## Change an answer

- `stackweight define --edit` asks for the numbers in the file again, with the present ones in brackets.
- `stackweight define --set users=5000 --edit --yes` changes one number and asks nothing.
- Or edit the file. In a project it is `.stackweight/load`. Your comments and your order stay when the command
  adds to it later.

A changed load is part of the next push, with a version number of its own. See
[Load versions](history.md#load-versions).

## Copies, and things declared twice

A test or staging system should not count as part of the live one. Say it once:

```console
$ stackweight define --copy staging
staging is a copy: it gets a total of its own.
```

`--live staging` takes it back.

Two deployments can declare the same thing, such as a shared network. It is counted once, in the first of
them. To count it in the other one, name its address and the deployment:
`stackweight define --owner infra:aws_s3_bucket.media=reports`. Give `both` when they are two things after all.

## Without a project

Give a folder. The answers go to `load.yaml` in the present folder, or to the file named with `--load`:

```console
$ stackweight define . --copy staging --yes

A request to api now goes on like this, for 1,000 users:
  api            base      1.74 /s      -
  shop-primary   base      1.74 /s      -
  events         base     0.174 /s      -
  feed           feed     0.174 /s     1%
  resize         photos   0.174 /s     0%

The times and sizes of use_api, run_feed and run_resize are starting figures. Set your own, in load.yaml.

Nothing is over its limit.   Next: stackweight evaluate . --copy staging --cluster k8s/feed:service=eks,region=ap-south-1,node_type=m7i.large --definitions load.yaml --prices FILE
```

The load file can't hold what a cluster is made of, so the last line gives the `--cluster` option to use from
then on. A project remembers it for you.

## In a script

- `--yes` takes the suggestion for everything not given.
- `--set KEY=VALUE` gives one answer. Repeat it for more.
- `--list` prints the open questions as JSON, each with its key, its suggestion and its choices.

Without a terminal and without `--yes`, the command never waits. It lists what is missing and ends with code 2:

```console
$ stackweight define --edit < /dev/null
error: these need an answer, and there is no terminal to ask on:
  users  How many people use it? [200,000]
  photos_per_user  Photos per user in a day? [2]
  views_per_user  Views per user in a day? [60]
  peak_factor  How many times busier than average is the busiest hour? [3]
  share_photo.then.0  How many times does feed run for each photo? [25]
Give them with --set KEY=VALUE, or take the suggestions with --yes.
```

All options are in the [command-line reference](../reference/cli.md#stackweight-define).
