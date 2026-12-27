# Autoscaling and load distribution

Stackweight reads the scaling rules and the load balancers in your code and plays your load through them.
You see how many instances run at each hour, when new ones come, whether they come in time, and what they
cost. You also see which group of servers gets a request, and how requests are spread over its instances.

You don't have to describe any of this. The smallest and largest size, the rules, the time plans, the
warm-up times and the shares of a load balancer are read from the code, in every format Stackweight reads.
The load definition only says what your users do.

- [From code to answer](#from-code-to-answer) is one complete example, with a day and a spike.
- [The same on Kubernetes](#the-same-on-kubernetes) has pods, nodes and a queue.
- [Scaling by the clock](#scaling-by-the-clock) plans for a rise you know of.
- [Which group gets a request](#which-group-gets-a-request) covers rules, weights and canary releases, and
  [how requests spread](#how-requests-spread-over-instances-and-zones) covers instances and zones.
- [Databases, functions and queues](#databases-functions-and-queues) scale as well.
- [What the code doesn't say](#what-the-code-doesnt-say) is what you may have to add.
- [In the web app](#in-the-web-app) shows the maps.
- [What is followed](#what-is-followed) lists the services of each cloud.
- [When something looks wrong](#when-something-looks-wrong) explains the messages.

## From code to answer

The example is a web site on AWS: a load balancer, and a group of servers that grows when their CPU is more
than 50% busy. The sizes for production are in a file of their own.

### The code

Save this as `infra/main.tf`:

```hcl
provider "aws" {
  region = "eu-west-1"
}

variable "servers_min" {
  default = 1
}

variable "servers_max" {
  default = 1
}

resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "public" {
  for_each          = { a = "10.0.1.0/24", b = "10.0.2.0/24" }
  vpc_id            = aws_vpc.main.id
  cidr_block        = each.value
  availability_zone = "eu-west-1${each.key}"
}

resource "aws_lb" "web" {
  load_balancer_type = "application"
  subnets            = [for subnet in aws_subnet.public : subnet.id]
}

resource "aws_lb_target_group" "web" {
  port     = 8080
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.web.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

resource "aws_launch_template" "web" {
  image_id      = "ami-0123456789abcdef0"
  instance_type = "m6i.large"
}

resource "aws_autoscaling_group" "web" {
  min_size            = var.servers_min
  max_size            = var.servers_max
  vpc_zone_identifier = [for subnet in aws_subnet.public : subnet.id]
  target_group_arns   = [aws_lb_target_group.web.arn]

  launch_template {
    id = aws_launch_template.web.id
  }
}

resource "aws_autoscaling_policy" "cpu" {
  name                   = "cpu"
  autoscaling_group_name = aws_autoscaling_group.web.name
  policy_type            = "TargetTrackingScaling"

  target_tracking_configuration {
    target_value = 50

    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}
```

And this as `infra/prod.tfvars`:

```hcl
servers_min = 2
servers_max = 10
```

Without a name for the environment, the group may only have one server, as the defaults say. `--env prod`
reads the production file too: see [Production, staging and the rest](environments.md).

### What the users do

A hundred thousand users open 60 pages a day each. A page takes 18 ms of CPU time and sends back 30 KB. Save
this as `load.yaml`:

```yaml
version: 1

drivers:
  users: {kind: count, value: 100000}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
  peak_factor: {kind: count, value: 3}

actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      url: GET /
      reply: 30KB
      steps:
        - {do: compute, time: 18ms}
```

`url` is what the users ask for. Which servers answer it is in the code: the load balancer's listener sends
it to the target group, and the Auto Scaling group is registered there.
[Load definitions](../definitions.md) explains the rest of the file.

### A day

Fetch the prices of your region, then play a day:

```sh
stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz \
  --service AmazonEC2 --service AWSELB --service AmazonVPC --service AWSDataTransfer

stackweight load infra --env prod --prices aws.jsonl.gz --definitions load.yaml --profile day
```

The first part is about a steady load, without a clock:

```text
Response time in ms, steady load:
ACTION     LOAD     PER S  IDLE  MEAN   P50   P95   P99
view_page  average  69.44  18.0  18.9  12.7  57.8  89.7
view_page  peak     208.3  18.0  20.0  13.4  61.3  96.1

Limits (2 of 2, the first to be full on top):
RESOURCE                   LIMIT      AVERAGE   PEAK  SCALED TO    AT START  HOLDS UNTIL
aws_autoscaling_group.web  CPU          31.2%  46.9%  4 instances     93.7%          16x
aws_autoscaling_group.web  bandwidth     1.1%   1.6%  4 instances      3.2%         469x
Peak: with the instances that scaling has by then. At start: the same load with those
it starts with.
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.

Requests go to:
  aws_autoscaling_group.web: application load balancer (aws_lb_target_group.web), each instance in turn

What scales:
RESOURCE                   NOW  BOUNDS             CHANGES WITH
aws_autoscaling_group.web    2  2 to 10 instances  CPU over 50%
...
```

- **`PEAK`** is at three times the average, with the servers that scaling has by then. **`SCALED TO`** says how
  many those are. **`AT START`** is the same load on the two servers the group starts with: they would be 94%
  busy.
- **`HOLDS UNTIL`** counts all ten servers the group may have. They are full at 16 times the average load.
- **`Requests go to`** names the load balancer and how it picks a server.
- **`What scales`** lists everything that changes its size, between which bounds, and by which rule.

Then comes the day:

```text
...
Profile: day, 24.0 h in steps of 60 s, peak 3x the average at 19:59
Requests: 6,000,000, 0 failed (0.0%)
Breaks first: nothing breaks
...
What scales, and when:
TIME   RESOURCE                   COUNT             WHY                 USD PER HOUR
17:06  aws_autoscaling_group.web  2 to 3 instances  CPU 52% over 50%           +0.11
18:16  aws_autoscaling_group.web  3 to 4 instances  CPU 50.0% over 50%         +0.11
21:56  aws_autoscaling_group.web  4 to 3 instances  CPU 37% under 50%          -0.11
23:12  aws_autoscaling_group.web  3 to 2 instances  CPU 32% under 50%          -0.11

Cost of this time: 21.89 USD, 665.80 USD per month if it repeats
Without a profile: 633.23 USD per month
  aws_autoscaling_group.web: 2.41 on average
...
```

Two servers are enough until the evening. The rule adds a third at 17:06 and a fourth at 18:16, and takes the
last one away at 23:12. `WHY` is the figure the rule saw and the one it compares it with. The last column is what
the change costs or saves for each hour.

The day costs 21.89 USD. `Without a profile` is the month at the average load all the time. The month of such
days costs 32.57 USD more, because of the evenings.

### A spike

Five times the average load, reached in five minutes and held for 40:

```sh
stackweight load infra --env prod --prices aws.jsonl.gz --definitions load.yaml \
  --profile spike:to=5,rise=5m,hold=40m
```

```text
...
Profile: spike, 1.8 h in steps of 5 s, peak 5x the average at 00:35
Requests: 1,208,300, 50,300 failed (4.2%)
Breaks first: aws_autoscaling_group.web: CPU is over capacity from 00:33 for 9.8 min, needing 156% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 2.5 min later and a new instance needs another 2 min to serve.

Over time (averages of requests, the worst of the rest):
TIME   PER S  SERVED  FAILED  P95 MS  FULLEST LIMIT                     USE  aws_autoscaling_group.web INSTANCES
00:00  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    2
00:09  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    2
00:18  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    2
00:26  152.9     148   24.7%  60,000  aws_autoscaling_group.web CPU  156.2%                                    2
00:35  347.2   258.2   36.0%  60,000  aws_autoscaling_group.web CPU  156.2%                                    4
00:44  347.2   345.7    5.4%  56,842  aws_autoscaling_group.web CPU   78.1%                                    7
00:53  347.2   347.2    0.0%    58.8  aws_autoscaling_group.web CPU   44.6%                                    7
01:01  347.2   347.2    0.0%    58.8  aws_autoscaling_group.web CPU   44.6%                                    7
01:10    295     295    0.0%    58.8  aws_autoscaling_group.web CPU   44.6%                                    7
01:19  72.22   72.22    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    7
01:28  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    6
01:37  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    2
01:45  69.44   69.44    0.0%    57.3  aws_autoscaling_group.web CPU   31.2%                                    2

What scales, and when:
TIME   RESOURCE                   COUNT             WHY                  USD PER HOUR
00:35  aws_autoscaling_group.web  2 to 3 instances  CPU 57% over 50%            +0.11
00:40  aws_autoscaling_group.web  3 to 4 instances  CPU 100% over 50%           +0.11
00:45  aws_autoscaling_group.web  4 to 6 instances  CPU 100% over 50%           +0.22
00:50  aws_autoscaling_group.web  6 to 7 instances  CPU 85% over 50%            +0.11
01:20  aws_autoscaling_group.web  7 to 6 instances  CPU 37% under 50%           -0.11
01:25  aws_autoscaling_group.web  6 to 2 instances  CPU 12.9% under 50%         -0.43

What happens:
  00:33  BREAKS  aws_autoscaling_group.web: CPU is over capacity from 00:33 for 9.8 min, needing 156% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 2.5 min later and a new instance needs another 2 min to serve.
                 try: aws_autoscaling_group.web: keep at least 4 instances ready before the rise (a scheduled action), 157.63 USD more per month: holds
  00:34  BREAKS  view_page: up to 36% of requests fail from 00:34 for 11 min.

What holds together, 157.63 USD more per month:
  1. aws_autoscaling_group.web: keep at least 4 instances ready before the rise (a scheduled action), 157.63 USD more per month

Cost of this time: 3.85 USD, 2.26 USD more than at the usual load
Without a profile: 633.23 USD per month
  aws_autoscaling_group.web: 4.09 on average
...
```

Ten servers could carry 16 times the average, so the limits look fine. The spike of five times still breaks
the group, because the servers come too late. Three waits add up:

1. **The figure is old.** AWS measures the CPU of a server every five minutes unless you pay for detailed
   monitoring. The rule at 00:35 saw 57%, while the servers were already full.
2. **The first steps are small.** A server can't be more than 100% busy. So with a target of 50% one step at
   most doubles the group, whatever the load is. Here it takes four steps to get from 2 to 7.
3. **A new server needs time.** It takes about two minutes until it answers its first request.

For ten minutes the servers can't keep up, and at the worst moment 36% of the requests fail.

### What fixes it

Under `What happens`, `try` is a change that was played through the same spike again. Four servers before the
rise are enough: they carry the load until the others are there. The 157.63 USD are the price of two more
servers all month. When you know at what time the rise comes, a [plan by the clock](#scaling-by-the-clock)
has them for those hours only.

You can try other changes yourself: change the code, or the load definition, and run the same command. For
this spike they give:

| Change | Requests that fail |
| --- | --- |
| None | 50,300 (4.2%) |
| Servers that answer after 45 seconds: a smaller image, or less to do at the start | 40,685 (3.4%) |
| Detailed monitoring: `monitoring { enabled = true }` in the launch template | 23,033 (1.9%) |
| Both | 13,866 (1.1%) |
| Four servers at the least: `servers_min = 4` | 0 (0.0%) |

The time until a new server answers is not in the code, so it goes into the load definition, as
[`ready_after`](#what-the-code-doesnt-say). AWS charges for detailed monitoring. Fetch the prices of
`AmazonCloudWatch` too to have it in the total.

`--check` ends the command with exit code 3 when something breaks, so a build can stop there: see
[In a pipeline](load.md#in-a-pipeline).

## The same on Kubernetes

On Kubernetes two things scale: the number of pods, and the number of nodes they run on. Both are played
together, so a pod that finds no room waits for a new node.

### Pods and nodes

This is the same web site as a Deployment with a HorizontalPodAutoscaler. Save it as `k8s/shop.yaml`:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: web
          image: registry.example.com/shop/web:1.4
          resources: {requests: {cpu: 500m, memory: 512Mi}, limits: {memory: 512Mi}}
          readinessProbe: {httpGet: {path: /ready, port: 8080}, initialDelaySeconds: 20}
---
apiVersion: v1
kind: Service
metadata: {name: web, namespace: shop}
spec:
  selector: {app: web}
  ports: [{port: 80, targetPort: 8080}]
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: shop
  namespace: shop
  annotations: {alb.ingress.kubernetes.io/target-type: ip}
spec:
  ingressClassName: alb
  rules:
    - host: shop.example.com
      http:
        paths:
          - {path: /, pathType: Prefix, backend: {service: {name: web, port: {number: 80}}}}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  scaleTargetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
  minReplicas: 3
  maxReplicas: 20
  metrics:
    - type: Resource
      resource: {name: cpu, target: {type: Utilization, averageUtilization: 60}}
```

`k8s-load.yaml` is the same load. Only the address is another one, the host of the Ingress:

```yaml
version: 1

drivers:
  users: {kind: count, value: 100000}
  pages_per_user: {kind: rate, value: 60, per: users, every: day}
  peak_factor: {kind: count, value: 3}

actions:
  view_page:
    rate: drivers.users * drivers.pages_per_user
    request:
      url: https://shop.example.com/
      reply: 30KB
      steps:
        - {do: compute, time: 18ms}
```

Manifests don't say what they run on, so `--cluster` does. It has between two and six nodes here. When the
cluster and its node groups are in your code, leave it out: see
[Say what the pods run on](kubernetes.md#say-what-the-pods-run-on).

```sh
stackweight prices fetch aws --region eu-west-1 --out aws-k8s.jsonl.gz \
  --service AmazonEC2 --service AWSELB --service AmazonVPC --service AWSDataTransfer \
  --service AmazonEKS

stackweight load k8s --prices aws-k8s.jsonl.gz --definitions k8s-load.yaml \
  --cluster service=eks,region=eu-west-1,node_type=m7i.large,min_nodes=2,max_nodes=6 \
  --profile spike:to=5,rise=2m,hold=40m
```

```text
...
What scales:
RESOURCE                                     NOW  BOUNDS        CHANGES WITH
kubernetes.kubernetes_cluster.cluster#nodes    2  2 to 6 nodes  pods without a place
kubernetes.kubernetes_deployment.shop/web      5  3 to 20 pods  CPU over 60%

Profile: spike, 1.8 h in steps of 4 s, peak 5x the average at 00:32
Requests: 1,170,800, 21,854 failed (1.9%)
Breaks first: kubernetes.kubernetes_deployment.shop/web: CPU is over capacity from 00:30 for 6.1 min, needing 208% at the worst. Scaling reacts 10 s later and a new instance needs another 30 s to serve.
...
What scales, and when:
TIME   RESOURCE                                     COUNT                    WHY                          USD PER HOUR
00:31  kubernetes.kubernetes_cluster.cluster#nodes  2 to 3 nodes             pods had no place                   +0.11
00:31  kubernetes.kubernetes_deployment.shop/web    5 to 7 pods              CPU 75% over 60%
00:31  kubernetes.kubernetes_deployment.shop/web    7 to 8 pods              CPU 95% over 60%
00:32  kubernetes.kubernetes_cluster.cluster#nodes  3 to 4 nodes             pods had no place                   +0.11
00:32  kubernetes.kubernetes_deployment.shop/web    8 to 10 pods             CPU 100% over 60%
00:34  kubernetes.kubernetes_cluster.cluster#nodes  4 to 5 nodes             pods had no place                   +0.11
00:34  kubernetes.kubernetes_deployment.shop/web    10 to 15 pods            CPU 100% over 60%
00:35  kubernetes.kubernetes_cluster.cluster#nodes  5 to 6 nodes, the most   pods had no place                   +0.11
00:35  kubernetes.kubernetes_deployment.shop/web    15 to 20 pods, the most  CPU 100% over 60%
01:18  kubernetes.kubernetes_deployment.shop/web    20 to 19 pods            CPU 13.9% under 60%
...
What happens:
  00:30  BREAKS  kubernetes.kubernetes_deployment.shop/web: CPU is over capacity from 00:30 for 6.1 min, needing 208% at the worst. Scaling reacts 10 s later and a new instance needs another 30 s to serve.
                 try: kubernetes.kubernetes_deployment.shop/web: let it grow to 21 pods, and kubernetes.kubernetes_cluster.cluster#nodes to 7 nodes, at the same cost per month: does not hold
                 try: kubernetes.kubernetes_deployment.shop/web: let it grow to 21 instances, at the same cost per month: does not hold
                 try: kubernetes.kubernetes_deployment.shop/web: keep at least 15 instances ready before the rise (a scheduled action), 251.33 USD more per month: holds
  00:32  BREAKS  view_page: up to 52% of requests fail from 00:32 for 5.8 min.
  00:35  RISK    kubernetes.kubernetes_deployment.shop/web: at its maximum of 20 instances from 00:35 for 37 min, still above its scaling target.
  00:35  RISK    kubernetes.kubernetes_cluster.cluster#nodes: at its maximum of 6 nodes, and from 00:35 for 43 min the pods need up to 7, so some wait.
...
```

Pods react faster than servers: the autoscaler looks every 15 seconds, and a pod is ready after half a minute.
But only on a node with room. From 00:31 on the pods had no place, and a new node takes about two minutes. At
00:35 both are at their most, and some of the 20 pods still wait for a seventh node.

- The percentages of an autoscaler are of the CPU that a pod asks for in its `requests`, not of a whole CPU.
- `NOW` is the number of pods at the average load.
- Pods have no price of their own here. The nodes do, so the last column is filled for the nodes only.
- The two changes with `does not hold` raise the limits. They don't help, because it is the time that is
  missing and not the room.

A `readinessProbe` or `startupProbe` with `initialDelaySeconds`, the `behavior` of the autoscaler, and settings
of the cluster autoscaler or Karpenter in the code all count. [Load on pods](kubernetes.md#load-on-pods) has more
examples, also for AKS, GKE and your own cluster.

### Pods that follow a queue

KEDA scales pods by the length of a queue. Here pods send mails, and there should be one pod for every three
messages that wait or are being worked on. The queue is in Terraform, the pods in a manifest. Save the first as
`mails/infra/main.tf` and the second as `mails/k8s/mailer.yaml`:

```hcl
provider "aws" {
  region = "eu-west-1"
}

resource "aws_sqs_queue" "mails" {
  name = "mails"
}
```

```yaml
apiVersion: apps/v1
kind: Deployment
metadata: {name: mailer, namespace: shop}
spec:
  selector: {matchLabels: {app: mailer}}
  template:
    metadata: {labels: {app: mailer}}
    spec:
      containers:
        - name: mailer
          image: registry.example.com/shop/mailer:1.4
          resources: {requests: {cpu: 250m, memory: 256Mi}, limits: {memory: 256Mi}}
---
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: {name: mailer, namespace: shop}
spec:
  scaleTargetRef: {name: mailer}
  minReplicaCount: 2
  maxReplicaCount: 30
  triggers:
    - type: aws-sqs-queue
      metadata:
        queueURL: https://sqs.eu-west-1.amazonaws.com/123456789012/mails
        queueLength: "3"
        awsRegion: eu-west-1
```

The load definition says how many mails there are and what one takes. A pod works on four at once, which no
manifest can say, so it stands under `runtime`. Save it as `mails-load.yaml`:

```yaml
version: 1

drivers:
  mails: {kind: rate, value: 200000, every: day}

services:
  provider: {kind: api, label: The mail provider}

actions:
  send_mail:
    rate: drivers.mails
    runs_on: kubernetes.kubernetes_deployment.shop/mailer
    request:
      steps:
        - {do: queue_message, to: aws_sqs_queue.mails, receive: 2KB}
        - {do: compute, time: 20ms}
        - {do: call, to: service.provider, wait: 400ms}

runtime:
  - {target: kubernetes.kubernetes_deployment.shop/mailer, concurrency: 4}
```

```sh
stackweight load mails --prices aws-k8s.jsonl.gz --definitions mails-load.yaml \
  --cluster service=eks,region=eu-west-1,node_type=m7i.large,min_nodes=2,max_nodes=6 \
  --profile spike:to=20,rise=1m,hold=10m
```

```text
...
What scales:
RESOURCE                                      NOW  BOUNDS        CHANGES WITH
kubernetes.kubernetes_cluster.cluster#nodes     2  2 to 6 nodes  pods without a place
kubernetes.kubernetes_deployment.shop/mailer    2  2 to 30 pods  messages waiting or in work over 3 each
...
What scales, and when:
TIME   RESOURCE                                      COUNT                    WHY                                                 USD PER HOUR
00:30  kubernetes.kubernetes_deployment.shop/mailer  2 to 6 pods              messages waiting or in work 8.5 each over 3 each
00:31  kubernetes.kubernetes_deployment.shop/mailer  6 to 12 pods             messages waiting or in work 69 each over 3 each
00:31  kubernetes.kubernetes_cluster.cluster#nodes   2 to 4 nodes             pods had no place                                          +0.23
00:31  kubernetes.kubernetes_deployment.shop/mailer  12 to 24 pods            messages waiting or in work 212 each over 3 each
00:31  kubernetes.kubernetes_cluster.cluster#nodes   4 to 5 nodes             pods had no place                                          +0.11
00:31  kubernetes.kubernetes_deployment.shop/mailer  24 to 30 pods, the most  messages waiting or in work 52 each over 3 each
00:36  kubernetes.kubernetes_deployment.shop/mailer  30 to 9 pods             messages waiting or in work 0.67 each under 3 each
...
What happens:
  00:30  SLOWS   kubernetes.kubernetes_deployment.shop/mailer: every worker is taken from 00:30 for 13 s; the work needs 144% of them.
                 try: kubernetes.kubernetes_deployment.shop/mailer: keep at least 7 instances ready before the rise (a scheduled action), at the same cost per month: holds
  00:31  SLOWS   kubernetes.kubernetes_deployment.shop/mailer: CPU is over capacity from 00:31 for 22 s, needing 159% at the worst. It was at its minimum of 2 when the load rose. Scaling reacts 7 s later and a new instance needs another 30 s to serve.
...
```

Nothing fails, because mails wait in the queue and not in front of a user. The group overshoots: messages pile
up while the first pods start, so it goes to 30 pods and is back at 7 five minutes later.

## Scaling by the clock

When you know the hour of a rise, a plan is better than a rule that reacts. Scheduled actions of an Auto
Scaling group are read with their time zone, and so are the plans of other services: see
[what is read](../reference/load-model.md#what-is-read-of-the-rules).

Copy the code with `cp -r infra infra-plan`, and save this as `infra-plan/evening.tf`. It has four servers ready
from 18:45 on, for a sale at 19:00:

```hcl
resource "aws_autoscaling_schedule" "before_sale" {
  scheduled_action_name  = "before-sale"
  autoscaling_group_name = aws_autoscaling_group.web.name
  time_zone              = "Europe/Berlin"
  recurrence             = "45 18 * * *"
  min_size               = 4
  max_size               = 10
  desired_capacity       = 4
}

resource "aws_autoscaling_schedule" "after_sale" {
  scheduled_action_name  = "after-sale"
  autoscaling_group_name = aws_autoscaling_group.web.name
  time_zone              = "Europe/Berlin"
  recurrence             = "0 21 * * *"
  min_size               = 2
  max_size               = 10
  desired_capacity       = 2
}
```

The plan and the spike have to be on the same clock. `starts` is the time at which the profile begins, and
`timezone` its zone. The spike begins 30 minutes later when nothing else is said. Copy `load.yaml` to
`sale.yaml` and add this line to it:

```yaml
load_profile: {kind: spike, to: 5, rise: 5m, hold: 40m, starts: "18:30", timezone: Europe/Berlin}
```

```sh
stackweight load infra-plan --env prod --prices aws.jsonl.gz --definitions sale.yaml
```

```text
...
What scales:
RESOURCE                   NOW  BOUNDS             CHANGES WITH
aws_autoscaling_group.web    2  2 to 10 instances  CPU over 50%; every day at 21:00 Europe/Berlin: sets 2 (and 1 more)

Profile: spike, 1.8 h in steps of 5 s, peak 5x the average at 00:35
Requests: 1,208,300, 0 failed (0.0%)
Breaks first: nothing breaks
...
What scales, and when:
TIME   RESOURCE                   COUNT             WHY                         USD PER HOUR
00:15  aws_autoscaling_group.web  2 to 4 instances  by the clock (before-sale)         +0.22
00:37  aws_autoscaling_group.web  4 to 5 instances  CPU 57% over 50%                   +0.11
00:42  aws_autoscaling_group.web  5 to 7 instances  CPU 76% over 50%                   +0.22
01:22  aws_autoscaling_group.web  7 to 4 instances  CPU 25% under 50%                  -0.32
...
```

Nothing fails. The table counts from the start of the profile, so 00:15 is 18:45. The rule on the CPU still works
beside the plan and adds the other servers.

Use the profile `week` when a plan differs between working days and the weekend. A plan can also be tried without
changing the code, as [`schedule`](../definitions.md#scaling-by-the-clock) in the load definition.

## Which group gets a request

A load balancer often has more than one group behind it: another one for each path, or a new version that gets a
small share first. With a `url` in the load definition, the rules in the code decide which group answers.

Copy the code with `cp -r infra infra-next`. Take the listener out of its `main.tf` and save this as
`infra-next/next.tf`. It sends one request in ten to a group with the next version:

```hcl
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.web.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "forward"

    forward {
      target_group {
        arn    = aws_lb_target_group.web.arn
        weight = 90
      }
      target_group {
        arn    = aws_lb_target_group.next.arn
        weight = 10
      }
    }
  }
}

resource "aws_lb_target_group" "next" {
  port     = 8080
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id
}

resource "aws_autoscaling_group" "next" {
  min_size            = 1
  max_size            = 4
  vpc_zone_identifier = [for subnet in aws_subnet.public : subnet.id]
  target_group_arns   = [aws_lb_target_group.next.arn]

  launch_template {
    id = aws_launch_template.web.id
  }
}
```

```sh
stackweight load infra-next --env prod --prices aws.jsonl.gz --definitions load.yaml
```

```text
...
Which group answers, by the rules in the code:
ACTION     LOAD     HANDLED BY                  SHARE  MEAN   P95  RULE
view_page  average  aws_autoscaling_group.web   90.0%  18.7  57.1  aws_lb_listener.http, default action
view_page  average  aws_autoscaling_group.next  10.0%  18.1  55.6  aws_lb_listener.http, default action
view_page  peak     aws_autoscaling_group.web   90.0%  19.4  59.2  aws_lb_listener.http, default action
view_page  peak     aws_autoscaling_group.next  10.0%  18.7  57.0  aws_lb_listener.http, default action

Limits (4 of 4, the first to be full on top):
RESOURCE                    LIMIT      AVERAGE   PEAK  SCALED TO    AT START  HOLDS UNTIL
aws_autoscaling_group.next  CPU           6.2%  18.8%                                 16x
aws_autoscaling_group.web   CPU          28.1%  42.2%  4 instances     84.4%        17.8x
aws_autoscaling_group.next  bandwidth     0.2%   0.6%                                469x
aws_autoscaling_group.web   bandwidth     1.0%   1.4%  4 instances      2.9%         521x
Peak: with the instances that scaling has by then. At start: the same load with those
it starts with.
...
```

Each group has its own share, its own response times, its own scaling and its own cost. The next version gets a
tenth of the requests and is still the first to be full, at 16 times the load: it has one server, and nothing in
the code adds others. The group beside it holds until 17.8 times.

The rules of API Gateway, CloudFront, Route 53, Google's URL maps, Azure's Application Gateway and Front Door,
Ingress, Gateway API and Istio are read in the same way, as are the canary steps of ingress-nginx, Argo Rollouts
and Flagger. [Requests by url](../definitions.md#requests-by-url) has the list, and what happens with rules that
look at a cookie or a client's network.

## How requests spread over instances and zones

A balancer decides which instance gets a request, and that changes how much a group can take. Its settings are
read from the code, and `Requests go to` in the output says what was found.

### Clients that stay with one server

Many balancers can send a client to the same server each time. New servers then only get clients that come from
now on. With this in the target group of the example, and the same spike,

```hcl
resource "aws_lb_target_group" "web" {
  port     = 8080
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id

  stickiness {
    type            = "lb_cookie"
    cookie_duration = 3600
  }
}
```

6.4% of the requests fail instead of 4.2%, and the output says why:

```text
  aws_autoscaling_group.web: application load balancer (aws_lb_target_group.web), each instance in turn; a client stays for 10 min
...
  00:38  RISK    aws_autoscaling_group.web: clients stay with their instance, so new ones stay idle and the older ones have up to 2.2 times the work of an average one from 00:38 for 15 min.
```

The 10 minutes are assumed. It is the time a client keeps coming, not the life of the cookie. Give your own as
`sticky` under [`balancing`](../definitions.md#balancing).

### A lost zone

The servers of the example are spread over two zones. To see what happens when one is gone, write it into a
scenario. Save this as `zone.yaml`:

```yaml
name: zone a is lost
load_inputs:
  driver_values: {users: 200000}
  load_profile:
    kind: steady
    duration: 1h
    events:
      - {zone: a, at: 20m, lasts: 15m, label: Zone a lost}
```

With four servers at the least:

```sh
stackweight load infra --env prod --var servers_min=4 --prices aws.jsonl.gz \
  --definitions load.yaml --scenario zone.yaml
```

```text
...
Profile: steady, 60 min in steps of 2 s, peak 1x the average at 00:00
Requests: 500,000, 3,589 failed (0.7%)
Breaks first: aws_autoscaling_group.web: the health check takes about 50 s to notice at 00:20 that instances are gone; until then up to 50% of its requests fail.
...
What scales, and when:
TIME   RESOURCE                   COUNT             WHY                               USD PER HOUR
00:20  aws_autoscaling_group.web  4 to 2 instances  zone eu-west-1a failed
00:23  aws_autoscaling_group.web  2 to 4 instances  new instances in the other zones

What happens:
  00:20  BREAKS  view_page: up to 50% of requests fail from 00:20 for 55 s.
  00:20  BREAKS  aws_autoscaling_group.web: the health check takes about 50 s to notice at 00:20 that instances are gone; until then up to 50% of its requests fail.
...
```

For 50 seconds the balancer still sends half of the requests to servers that are gone, until its health checks
have failed often enough. Then the two servers that are left take everything, and the group starts others in their
zone. With `health_check { interval = 10 }` in the target group it takes 20 seconds to notice.

`target` with `capacity: 0.5` takes half of one group away instead of a zone. All events are under
[Load profile](../definitions.md#load-profile).

## Databases, functions and queues

Whatever changes its size by itself is played in the same way, not only servers. The repository has a shop in
which seven kinds of things scale. Run it from [a clone](install.md#from-a-clone). The table needs no prices:

```sh
SHOP=packages/core/tests/fixtures/systems/scaling_shop

uv run stackweight load $SHOP --definitions $SHOP/load.yaml
```

```text
...
What scales:
RESOURCE                                      NOW  BOUNDS                CHANGES WITH
aws_autoscaling_group.api                       2  2 to 8 instances      CPU over 55%; every day at 23:00 UTC: sets 3 (and 1 more)
aws_dynamodb_table.sessions                    40  40 to 400 read units  throughput in use over 70%
aws_ecs_service.images                          1  1 to 10 tasks         CPU over 60%
aws_eks_node_group.general                      2  2 to 12 nodes         pods without a place
aws_lambda_function.receipts                    -  0 to 60 environments  follows the load by itself
aws_rds_cluster.orders                          -  1 to 16 ACUs          follows the load by itself
kubernetes.kubernetes_deployment.shop/search    4  2 to 20 pods          CPU over 60%
...
```

| What | How it scales here |
| --- | --- |
| A serverless database (Aurora) | Its capacity follows the work, and takes about two and a half minutes to double |
| Read replicas, read pools | Target tracking on their CPU or connections. Send reads to the readers in the load definition |
| A table (DynamoDB, Keyspaces, Cosmos DB) | The throughput you set, with its rules, or on demand |
| Functions (Lambda, Cloud Run, Azure Functions) | One place for each request at once, up to the limit in the code or of the account. The first request of a new one waits for its start |
| Workers of a queue | By the messages that wait. What is late waits longer and doesn't fail |
| Disks that grow by themselves | By the data they hold: the cost has the size they grew to |

The database is often what fails after servers have scaled well: more servers ask it for more. When its CPU has a
`compute` step in the load definition, it stands in the same list of limits.

## What the code doesn't say

A few things are not in infrastructure code. They have a usual value, which the output lists under `Assumed`, or
with `--assumptions` with its source. Write your own into the load definition when it differs:

| Not in the code | Write | When left out |
| --- | --- | --- |
| How long a new instance takes to answer | `ready_after: 45s` | 2 minutes for a server, 30 seconds for a pod on a node with room |
| How many requests one instance works on at once | `concurrency: 32` | No limit |
| A rule that is not in the code, or was changed by hand | `scaling: {min: 2, max: 10, metric: cpu, target: 50}` | The instances in the code, and nothing is added |
| How long a client stays, and how many there are | `balancing: {sticky: 15m, clients: 400}` | 10 minutes when the balancer makes clients stay |
| What one unit of a service can take, such as a Spanner node | `limits` under `services` | The number of units stays, and the output says which limit is missing |

The first four stand under `runtime`, for the resource they are about:

```yaml
runtime:
  - target: aws_autoscaling_group.web
    ready_after: 45s
    concurrency: 32
```

What you write wins over the code. All settings are under [Scaling](../definitions.md#scaling),
[Balancing](../definitions.md#balancing) and [Services](../definitions.md#services).

## In the web app

Every map of a scan shows what scales, how many instances there are and how many there may be.

![The resource map of a shop in the afternoon: servers, tasks, pods and nodes each have a row of slots, and a time bar under the map stands at 15:42, when the api servers go from 5 to 6.](../assets/screenshots/scaling-map-light.png)

A part that scales has a row of slots, one for each instance. Filled slots work, and empty outlines are room for
more. At rest the map shows the stack with the count the code starts with, and what scaling adds by the peak in
grey. Press play on the bar under the map, or pick a moment, and the slots fill and empty as the day goes on. The
bar names the change at that moment, its reason and what the stack costs an hour. [The signs](web.md#what-scales)
are explained in the guide to the web app.

**Load flow** shows the same along the way of the requests, so you see which part grows because of which traffic:

![The load flow of the same shop at 18:36, with the api servers at their most, 8, and more functions starting.](../assets/screenshots/scaling-load-flow-light.png)

**Over time** has one row for each part that scales: its count through the day, and every change with its time,
its reason and its cost.

![Over time: the count of the nodes and tasks through the day as steps, with a list of each change under it.](../assets/screenshots/scaling-over-time-light.png)

**A comparison** of two scans says what scales differently and what that can add to the bill at the peak:

![A comparison: under the price of each edit stands that the feed service may now have 12 pods, where it had 8, up to 98 dollars more a month.](../assets/screenshots/scaling-compare-light.png)

The page of a project's **Deployments** shows what scales in each deployment and in a test copy. On the left of a
scan you see what an environment file that isn't in use would change about the sizes.

The terminal says the same about two versions. For the plan by the clock above:

```sh
stackweight compare infra infra-plan --env prod --prices aws.jsonl.gz --load load.yaml
```

```text
...
Scaling:
  web autoscaling group: every day at 21:00 Europe/Berlin: sets 2; every day at 18:45 Europe/Berlin: at least 4, sets 4
...
```

## What is followed

*Followed* means that the played load changes its size. *Only named* means that the result says that it scales and
why it isn't followed. Its price is then that of the size in the code, or of your
[usage figures](../definitions.md#usage-figures).

| Cloud | Followed | Only named, and why |
| --- | --- | --- |
| AWS | Auto Scaling groups with all their rules, plans, warm pools and spot instances; ECS services and the machines under them; Lambda; App Runner; Elastic Beanstalk; Spot Fleets; SageMaker endpoints; readers and serverless capacity of Aurora, Neptune and DocumentDB; DynamoDB; Keyspaces; ElastiCache shards; Kinesis on demand; storage of RDS and MSK | Batch, EMR, Glue, Redshift, managed Airflow: they follow jobs or queries, which a load definition doesn't have. OpenSearch Serverless, MSK Serverless, NAT gateways: AWS doesn't say how fast they grow. Replicas of ElastiCache and indexes of DynamoDB: the load doesn't say which reads go there |
| Azure | Scale sets; App Service plans; Functions; Container Apps; serverless SQL; Cosmos DB containers; Event Hubs Standard; Service Bus Premium and API Management, with the limit of a unit from you; Application Gateway v2 | Cosmos DB databases with shared throughput: nobody says how the containers share it. Event Hubs Premium: no published figure for a unit. Synapse, Data Explorer, Stream Analytics: the load has no such jobs |
| Google Cloud | Managed instance groups; Cloud Run; functions; App Engine; Spanner and Bigtable with one cluster, with what a node does from you; read pools of Cloud SQL and AlloyDB | Bigtable with several clusters: which one a request goes to isn't known. BigQuery, Dataflow, Dataproc: the load has no such jobs. VPC connectors: the load doesn't pass them |
| Kubernetes | HorizontalPodAutoscaler with every metric and `behavior`; KEDA; Knative; the cluster autoscaler; Karpenter; pods held back by a ResourceQuota or moved by a PriorityClass | VerticalPodAutoscaler: it goes by days of use. Node pools that AKS or GKE make by themselves: the cloud picks the machines. OpenShift's MachineAutoscaler: the machines aren't in the code |

How each one behaves, with its delays, and all that is only named, is in
[the load model](../reference/load-model.md#autoscaling).

## When something looks wrong

| What you see | What it means and what to do |
| --- | --- |
| A group that scales is not under `What scales` | Its smallest and largest size are the same, often because the sizes are in a file that isn't read. Look for `prod.tfvars is not in use` at the top, and add `--env prod` |
| `Nothing adds instances` | No rule in the code changes the size of this part. Add one, or say it under `runtime` when it is set by hand |
| `at its maximum of 10 instances` | It needs more than it may have. Raise the maximum, or look at `try` for what holds |
| `does not hold` after `let it grow to` | More room doesn't help, because new instances come too late. Have more ready before the rise |
| `no limit` as a response time | With all that scaling adds, a part is still over 100% busy |
| `pods had no place` | The nodes are full. A pod waits until a new one is there |
| `Not known, so not part of the simulation` | A rule looks at something the load doesn't have, or a limit has no figure. The line says which |
| The spike and the plan don't meet | They are on different clocks. Set `starts` and `timezone` in the `load_profile` |
| `give a host name in the url, or the balancer in 'path'` | The request may come in at several balancers. Say which one: see [Requests by url](../definitions.md#requests-by-url) |

## Next

- [Evaluate load and bottlenecks](load.md): how to read the other tables, and how to measure your own figures
- [Load definitions](../definitions.md): every setting of scaling and balancing
- [How load is worked out](../reference/load-model.md): the rules of each platform and their sources
- [Compare two versions](compare.md) before you change a size
