# Estimate Kubernetes

A manifest costs nothing by itself. The money is in the nodes its pods need, the load balancers
and disks the cloud makes for it, or the pods where the cloud bills pods. Stackweight reads the
manifests, packs the pods onto nodes the way the cluster would, and prices what that takes. It
works for Amazon EKS, Azure AKS and Google GKE, and for the same manifests on any of them.

It reads:

- **manifests**, YAML or JSON, one object or many in a file;
- **Kustomize overlays**, with their bases, components, patches and generators;
- **Helm charts**, with values files and the subcharts in `charts/`;
- **Terraform**: the cluster and its node pools, and objects written with the Kubernetes and
  Helm providers.

Nothing is run. No `kubectl`, `kustomize` or `helm` is needed, no cluster is contacted and
nothing is downloaded. The values of Secrets are never kept.

- [Try it](#try-it)
- [Say what the pods run on](#say-what-the-pods-run-on)
- [Node pools](#node-pools)
- [Kustomize](#kustomize)
- [Helm](#helm)
- [Load on pods](#load-on-pods)
- [What stays unknown](#what-stays-unknown)
- [Where the figures come from](#where-the-figures-come-from)

## Try it

The repository has a small shop: an EKS cluster and a database in Terraform, and the shop's
manifests beside them. Get the prices once:

```sh
stackweight prices fetch aws --region ap-south-1 \
  --service AmazonEC2 --service AmazonEKS --service AmazonECS --service AWSELB \
  --service AmazonRDS --service AmazonVPC --service AWSDataTransfer --service AmazonCloudWatch \
  --out aws.jsonl.gz
```

`AmazonECS` holds the prices of Fargate, which EKS uses too. For AKS fetch `azure`, and for GKE
`gcp`, as [Estimate monthly cost](estimate.md) shows.

```sh
stackweight estimate packages/core/tests/fixtures/stacks/kubernetes/shop --prices aws.jsonl.gz
```

After the line items and the total comes the cluster:

```text
Cluster aws_eks_cluster.shop
  NODE POOL                   MACHINE    NODES  CPU ASKED  MEMORY ASKED  MONTHLY USD
  aws_eks_node_group.general  m7i.large      3        81%           46%       245.93
  WORKLOAD                                            PODS   CPU  MEMORY GIB  MONTHLY USD  NOTE
  kubernetes.kubernetes_deployment.shop/checkout         2     2           1        56.94
  kubernetes.kubernetes_stateful_set.shop/sessions       3  0.75           6        41.47
  kubernetes.kubernetes_deployment.shop/web              3  0.75        0.75        22.69
  kubernetes.kubernetes_deployment.shop/catalogue        2   0.4           1        14.25
  kubernetes.kubernetes_deployment.shop/cart             2   0.2        0.25         6.23
  kubernetes.kubernetes_daemonset.logging/log-agent      3  0.15        0.29         5.05
  kubernetes.kubernetes_cron_job.shop/nightly-export     0     0           0            -  how long one of its 30 runs a month takes is not known; give run_minutes
  Not asked for by any workload: 99.29 USD per month
  Note: each node also runs the network agent (50m), kube-proxy (100m) and two CoreDNS pods (100m, 70Mi each) (assumed)
```

How to read it:

- **Nodes** are priced once, as the lines of the node pool. The workloads' amounts are shares of
  that cost, not on top of it.
- **CPU and memory asked** is what the pods' requests take of the room the nodes have for pods.
  Requests decide how many nodes are needed, never limits or real use, because that is what the
  scheduler goes by.
- **A workload's share** follows what its pods ask for. A core counts as much as 7.46 GiB of
  memory, the ratio of Google Cloud's prices for the two.
- **Not asked for** is room on the nodes that nobody has requested. A large figure means that
  smaller or fewer nodes would do.

The load balancer that the Ingress makes and the disks behind the volume claims are in the line
items under the object that makes them, such as
`kubernetes.kubernetes_ingress.shop/web#load_balancer`.

## Say what the pods run on

When the stack has one cluster, the manifests run on it. When it has none, Stackweight does not
guess: the workloads show as not priced, with one setting to fill in. Give it with `--cluster`:

```sh
stackweight estimate ./manifests --prices aws.jsonl.gz \
  --cluster cloud=aws,region=ap-south-1,node_type=m7i.large
```

| Key | Meaning |
|---|---|
| `cloud` | `aws`, `azure` or `gcp` |
| `region` | The cloud's region code |
| `node_type` | The nodes' machine type, such as `m7i.large`, `Standard_D4s_v5` or `e2-standard-4`. `fargate` (EKS) and `autopilot` (GKE) bill each pod instead of nodes |
| `nodes` | A fixed number of nodes. Without it there are as many as the pods need |
| `min_nodes`, `max_nodes` | The fewest and the most nodes an autoscaler keeps |
| `cluster` | With several clusters in the stack, the address of the one to use |

The cloud is worked out when the manifests give it away, for example an Ingress of class `alb` or
a disk of `pd.csi.storage.gke.io`. It is shown as an assumption.

**Several directories, several clouds.** A stack can hold a production overlay for one cloud and
a staging overlay for another. Each overlay, chart or set of manifests is a deployment of its
own. Put its directory before the settings, and repeat the option:

```sh
stackweight estimate ./deploy --prices aws.jsonl.gz --prices gcp.jsonl.gz \
  --cluster overlays/production:cloud=aws,region=ap-south-1,node_type=m7i.large \
  --cluster overlays/staging:cloud=gcp,region=us-central1,node_type=e2-standard-4
```

With several clusters in the stack's own Terraform, name the one each directory uses:
`--cluster "overlays/staging:cluster=google_container_cluster.staging"`. Objects that can only
belong to one cloud go to that cloud's cluster by themselves.

**In a scenario**, and in the web app's scan page, the same settings are the attributes of
`kubernetes.kubernetes_cluster.cluster`. A scenario file for `stackweight evaluate`:

```yaml
name: three large nodes
attribute_fills:
  kubernetes.kubernetes_cluster.cluster:
    cloud: aws
    region: ap-south-1
    node_type: m7i.large
    nodes: 3
```

So one set of manifests can be compared across machine types and clouds, scenario by scenario.
Pods that find no room are listed instead of priced:

```text
  kubernetes.kubernetes_deployment.shop/web: 5 pods wait for a node: the node pools are at their maximum size
```

## Node pools

| In the code | Nodes |
|---|---|
| A pool with a fixed count | That many. Pods that do not fit wait |
| An autoscaled pool (AKS, GKE, or EKS with the cluster autoscaler or Karpenter in the stack) | As many as the pods need, between the minimum and the maximum |
| An EKS node group with `min_size` and `max_size` but no autoscaler in the stack | The count in the code while it is enough. When it is not, an autoscaler is assumed, and said |
| A Karpenter `NodePool` | As many as the pods need, of the type that carries them for the least money among those its `requirements` allow, up to its `limits` |
| EKS Auto Mode (`compute_config`) | The same, with the built-in pools, plus AWS's fee for each node |
| EKS Fargate profiles, GKE Autopilot | None. Each pod is billed for the size the cloud rounds it up to |

Pods are placed first fit, largest first, as the cluster autoscaler counts. Node selectors,
required affinity, taints and tolerations, topology spread over zones, anti-affinity, pod limits
per node, DaemonSets, LimitRange defaults and ResourceQuotas are all respected.

A Karpenter pool runs one type at every load, picked for the pods as they are without load. A
real cluster mixes sizes. When a `NodePool` allows spot nodes as well as on-demand ones, the
on-demand price is used and said, because it is the most the nodes can cost.

## Kustomize

Name the overlay. Its bases are read from wherever it names them on your computer, as
`kubectl apply -k` does:

```sh
stackweight estimate deploy/overlays/production --prices aws.jsonl.gz \
  --cluster region=ap-south-1,node_type=m7i.large
```

For a directory with several overlays, each overlay is a deployment and is counted by itself; a
base that some overlay uses is not. For an upload in the web app, zip the directory that holds
both the overlays and the bases.

What is built: `resources`, `components`, `namespace`, `namePrefix` and `nameSuffix`, `labels`,
`commonLabels`, `commonAnnotations`, `images`, `replicas`, `patches` (strategic merge and JSON
6902), `configMapGenerator`, `secretGenerator`, `replacements`, `vars` and `helmCharts` whose
chart is in the stack.

Not built, and named in a warning: plugins (`generators`, `transformers`, `validators`) and bases
at a web address. Copy such a base into the repository to count it. Generated names have no hash
at the end.

## Helm

Name the chart. Values files and single values go in as Terraform's do:

```sh
stackweight estimate ./chart --prices aws.jsonl.gz \
  --var-file values-prod.yaml --var services.frontend.autoscaling.min=8 \
  --cluster cloud=aws,region=ap-south-1,node_type=m7i.large
```

`--var-file` takes `.yaml` files for charts, in order, over the chart's own `values.yaml`, and
`--var` wins over all of them. A path inside the chart is enough. The release is named after the
chart and goes to the namespace `default`. A chart that a `helm_release` in Terraform or a
kustomization deploys gets the name, namespace and values given there.

The templates are evaluated by Stackweight's own reader of Helm's template language. A template
it cannot evaluate is named with its line, and the others are still read.

- Subcharts are read from `charts/`, unpacked or as `.tgz`. Run `helm dependency build` before
  you scan, or the dependency shows as not known. An upload leaves nested archives out, so unpack
  them first: `tar -xzf charts/redis-19.0.0.tgz -C charts`.
- `lookup` finds nothing, because there is no cluster to ask.
- Hooks for `helm test` are left out: they run only when somebody asks for a test.
- A `helm_release` of a chart that is not in the stack is shown as not known. Vendor the chart to
  count it.

## Load on pods

Pods are targets in [load definitions](../definitions.md) like any other resource. Traffic goes
from the Ingress to the pods, to other Services, and out to the database:

```yaml
actions:
  browse:
    rate: "drivers.pages * drivers.shoppers"
    latency_ms: 60
    ops: {db_connection: 1}
    request:
      path: ["kubernetes.kubernetes_ingress.shop/web"]
      at: "kubernetes.kubernetes_deployment.shop/web"
      reply: 12KB
      memory: 2MiB
      steps:
        - {do: cache_read, to: "kubernetes.kubernetes_service.shop/sessions"}
        - {do: call, to: "kubernetes.kubernetes_service.shop/catalogue", receive: 8KB, wait: 15ms}
        - {do: compute, to: "kubernetes.kubernetes_deployment.shop/catalogue", time: 5ms}
        - {do: db_read, to: "aws_db_instance.catalogue", times: 3, wait: 2ms}
        - {do: compute, time: 9ms}
```

An Ingress, a Gateway or a Service of type LoadBalancer stands for the load balancer the cloud
makes for it. Any other Service stands for the workloads it selects. `compute` steps, or the
operation `cpu_ms`, are what make autoscalers move, so give them for every workload that matters.

The whole file is `packages/core/tests/fixtures/definitions/kubernetes_shop.yaml`:

```sh
stackweight evaluate packages/core/tests/fixtures/stacks/kubernetes/shop --prices aws.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/kubernetes_shop.yaml
```

```text
Bottlenecks (10 of 10, by peak use):
RANK  RESOURCE                                         DIMENSION     PEAK USE  SATURATION SCALE
   1  kubernetes.kubernetes_deployment.shop/catalogue  cpu_ms_per_s    200.0%              0.5x
   2  kubernetes.kubernetes_deployment.shop/web        pods            110.8%            0.903x
   3  aws_eks_node_group.general                       nodes            48.3%                 -
   4  aws_eks_node_group.general                       cpu_ms_per_s     47.2%             2.12x
   5  kubernetes.kubernetes_deployment.shop/web        cpu_ms_per_s     18.0%             5.56x
   6  kubernetes.kubernetes_deployment.shop/checkout   cpu_ms_per_s      2.8%               36x
   7  aws_db_instance.catalogue                        connections       2.8%               36x
   8  kubernetes.kubernetes_deployment.shop/web        memory_mb         0.4%              224x
   9  kubernetes.kubernetes_deployment.shop/checkout   memory_mb         0.4%              235x
  10  aws_nat_gateway.main                             network_bps       0.0%                 -
```

The two `catalogue` pods may use half a core each, from the namespace's LimitRange, and need two
cores at peak: they are throttled at half of today's traffic. Next, `web` wants 22 pods and its
autoscaler may start 20. The nodes never run out of room, because `web` stops growing first.

| Row | What it compares |
|---|---|
| `cpu_ms_per_s`, `memory_mb` of a workload | The load against the pods' limit times the most pods there can be |
| `pods` of a workload | The pods the autoscaler wants against its `maxReplicas`, or against what the namespace's ResourceQuota lets start |
| `nodes` of a pool | What the pods ask for against the most nodes the pool may have. It passes 100% when a pod finds no node |
| `cpu_ms_per_s` of a pool | The CPU time the pods use against the cores of the nodes that run at that load |

A workload without a CPU limit has no CPU row of its own, since its pods may use whatever the
node has free: watch its nodes' row. Requests per second have no row until you
[import a measurement](load.md) of what one workload answers.

Cost follows the load too. The pods and nodes of the estimate are those of the average load, hour
by hour when the definitions have a `time_profile`, and `--sweep` shows the bill from 0.1 to 5
times today's load.

**A whole day.** `stackweight load` plays a day, a spike or your own figures through the cluster
minute by minute. Autoscalers add pods every 15 seconds, a pod without room waits for a node, a
new node takes minutes to join, and a node that nobody needs goes away after ten:

```sh
stackweight load packages/core/tests/fixtures/stacks/kubernetes/shop --prices aws.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/kubernetes_shop.yaml --profile day:peak=2
```

```text
Breaks first: kubernetes.kubernetes_deployment.shop/catalogue: CPU is over capacity from 00:00 for 43 min, needing 137% at the worst. Nothing adds instances.
```

It names what breaks and when, the changes that hold, and what the day costs with the nodes each
hour had. When pods wait because a pool may not grow, the finding is about the pool, such as
`at its maximum of 5 nodes, and from 17:58 for 4.3 h the pods need up to 7, so some wait`. More
is in [Load over time](load.md#load-over-time).

**Autoscalers.** A HorizontalPodAutoscaler or a KEDA `ScaledObject` is followed on CPU, memory and
metrics counted in requests (a name with `request`, `http`, `rps` or `qps`). Any other metric,
such as the length of a queue, cannot be read from the load: the workload stays at its minimum and
the note says so.

**Without definitions** you can give the figures yourself in the `--usage` file. They are for the
whole workload, all pods together:

```yaml
kubernetes.kubernetes_deployment.shop/web: {cpu_ms_per_s: 1800, requests_per_s: 200}
kubernetes.kubernetes_cron_job.shop/nightly-export: {run_minutes: 40}
```

| Key | Meaning |
|---|---|
| `cpu_ms_per_s` | CPU time in milliseconds per second; 1000 is one core |
| `memory_mb` | Memory that requests hold at once |
| `requests_per_s`, `messages_per_s` | For autoscalers that count them |
| `run_minutes` | How long one run of a CronJob takes |

## What stays unknown

Nothing that could not be read is shown as $0. It is listed with what to do about it:

- Workloads without a cluster to run on. Use `--cluster`.
- Objects of an operator, such as a Kafka cluster: the operator decides what runs for them. Add
  the Deployment or StatefulSet it makes to count it.
- Charts and bases that are not in the stack.
- An Ingress whose controller is not in the stack: what the controller and its load balancer cost
  is not counted.
- Storage classes that the stack does not declare and the cloud does not provide, Azure Files, and
  Google's Hyperdisk.
- Spot nodes, when a pool runs nothing else. Their price changes all day.
- Machines that Karpenter would pick on Azure. Name a node type.
- How long a Job takes. The nodes are not sized for jobs that run now and then.

The estimate names the clusters' own pods (network, DNS, metrics) as an assumption, since the
clouds do not list them in one place.

## Where the figures come from

| Figure | Source |
|---|---|
| CPU and memory a node keeps from pods | EKS: the node image's own [bootstrap code](https://github.com/awslabs/amazon-eks-ami), and the 7.5% of memory [Karpenter](https://karpenter.sh/docs/reference/settings/) allows for the operating system. AKS: [node resource reservations](https://learn.microsoft.com/azure/aks/node-resource-reservations). GKE: [node allocatable resources](https://cloud.google.com/kubernetes-engine/docs/concepts/plan-node-sizes) |
| Pods per node | EKS: the image's list of [addresses per type](https://github.com/awslabs/amazon-eks-ami). AKS and GKE: their documented defaults |
| Scaling rule | [Horizontal pod autoscaling](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/#algorithm-details) |
| Placing pods | [Cluster autoscaler](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md) and [Karpenter](https://karpenter.sh/docs/faq/) |
| EKS Auto Mode pools | [Built-in node pools](https://docs.aws.amazon.com/eks/latest/userguide/set-builtin-node-pools.html) |
| Fargate sizes | [Fargate pod configuration](https://docs.aws.amazon.com/eks/latest/userguide/fargate-pod-configuration.html) |
| Prices | The provider's own price list, from your snapshot |

## From Python

```python
from pathlib import Path

from stackweight.kubernetes.choice import ClusterChoice
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

place = ClusterChoice(cloud="aws", region="ap-south-1", node_type="m7i.large")
stack = parse_stack(Path("./manifests"), ParseOptions(clusters={"": place}))
for resource in stack.resources:
    print(resource.address, resource.type)
```

`Estimate.clusters` holds the table above as data. See the
[Python API](../reference/python-api.md#kubernetes).
