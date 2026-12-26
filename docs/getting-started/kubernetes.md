# Estimate Kubernetes

A manifest costs nothing by itself. The money is in the nodes its pods need, the load balancers
and disks the cloud makes for it, or the pods where the cloud bills pods. Stackweight reads the
manifests, packs the pods onto nodes the way the cluster would, and prices what that takes.

Every large provider sells Kubernetes under a name of its own: Amazon EKS, Azure AKS and Google
GKE. You can also run it yourself, on cloud machines or on your own hardware. The manifests stay
the same and the bill does not, so each of the four is
[priced by its own rules](#the-four-services).

It reads:

- **manifests**, YAML or JSON, one object or many in a file;
- **Kustomize overlays**, with their bases, components, patches and generators;
- **Helm charts**, with values files and the subcharts in `charts/`;
- **Terraform**: the cluster and its node pools, and objects written with the Kubernetes and
  Helm providers.

Nothing is run. No `kubectl`, `kustomize` or `helm` is needed, no cluster is contacted and
nothing is downloaded. The values of Secrets are never kept.

- [Try it](#try-it)
- [The four services](#the-four-services)
- [Say what the pods run on](#say-what-the-pods-run-on)
- [Run it yourself](#run-it-yourself)
- [Node pools](#node-pools)
- [Kustomize](#kustomize)
- [Helm](#helm)
- [Load on pods](#load-on-pods)
- [What stays unknown](#what-stays-unknown)
- [Warnings](#warnings)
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

Without a network, use the price rows in the repository. They are the ones the shop needs, copied
from the same list, and give the same figures:

```sh
stackweight prices import packages/core/tests/fixtures/pricing/snapshots/aws_kubernetes.rows.jsonl \
  --out aws.jsonl.gz --source "rows of the AWS price list"
```

```sh
stackweight estimate packages/core/tests/fixtures/stacks/kubernetes/shop --prices aws.jsonl.gz
```

After the line items and the total comes the cluster:

```text
Cluster aws_eks_cluster.shop (Amazon EKS)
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

- **The service** that runs the cluster is named beside its address.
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

## The four services

| | Amazon EKS | Azure AKS | Google GKE | Self-managed |
| --- | --- | --- | --- | --- |
| Name in `--cluster` | `service=eks` | `service=aks` | `service=gke` | `service=self-managed` |
| Control plane | A fee an hour, higher for a version in extended support | Free tier: nothing. Standard and Premium: a fee an hour. Automatic: a higher one | A fee an hour | No fee: one more machine to pay for, or three to survive the loss of one |
| Nodes | EC2 instances and their disks. Auto Mode adds a fee for each | Virtual machines and their disks. Automatic adds a fee for each vCPU | Compute Engine machines and their disks | The machines you name, or what your hardware costs you a month |
| Pods billed without nodes | Fargate | Virtual nodes, as container instances | Autopilot | None |
| Kept from pods on a node | A share of the CPU, memory by the number of pods, and 7.5% for the operating system | A share of the CPU, and memory by the number of pods | A share of the CPU and of the memory | 100 MiB of memory. On EC2 also 7.5% for the operating system |
| Most pods on a node | What its network addresses allow: 29 on an `m7i.large` | 250; 110 with kubenet, 30 with an address from the network for each pod | 110 | 110 |
| A Service of type `LoadBalancer` | A load balancer of its own | An address on the cluster's one load balancer | A forwarding rule of its own | Nothing, unless the stack has MetalLB, kube-vip or the cloud's controller. k3s brings its own |
| A volume claim | An EBS volume | A managed disk | A persistent disk | What the stack's storage class makes. k3s uses the node's own disk |

A price for each comes from your snapshot. A setting in the code, such as `max_pods` or a
storage class, wins over the defaults above.

**How the service is known.** Stackweight looks in this order, and the estimate names it beside
the cluster:

1. What you say with `--cluster`.
2. A cluster that the same stack declares, in any format: Terraform, CloudFormation, CDK, ARM or
   Bicep. Virtual machines whose start script runs kubeadm, k3s, RKE2 or MicroK8s count as a
   self-managed cluster.
3. What the manifests give away, shown as an assumption with the clue it rests on:

| Clue | Points to |
| --- | --- |
| Node selector `eks.amazonaws.com/...`, annotation `eks.amazonaws.com/role-arn`, storage class of `ebs.csi.eks.amazonaws.com` | EKS |
| Node selector `kubernetes.azure.com/...`, ingress class `webapprouting.kubernetes.azure.com` | AKS |
| Node selector `cloud.google.com/gke-...`, annotation `networking.gke.io/...`, ingress class `gce` | GKE |
| Objects of MetalLB, k3s or RKE2, a kubeadm file, storage class of `rancher.io/local-path` | Self-managed; the cloud stays unknown |
| Ingress class `alb`, storage class of `ebs.csi.aws.com`, `disk.csi.azure.com` or `pd.csi.storage.gke.io` | The cloud. Its own service is assumed, because these also run on clusters you manage |

When the clues disagree, or there are none, the service stays unknown and so does the price.

## Say what the pods run on

When the stack has one cluster, the manifests run on it. When it has none, Stackweight does not
guess: the workloads show as not priced, with one setting to fill in. Give it with `--cluster`:

```sh
stackweight estimate ./manifests --prices aws.jsonl.gz \
  --cluster service=eks,region=ap-south-1,node_type=m7i.large
```

| Key | Meaning |
| --- | --- |
| `service` | `eks`, `aks`, `gke` or `self-managed`. The first three need no `cloud` |
| `cloud` | `aws`, `azure` or `gcp`, or `own` for hardware of your own. Without `service` it means that cloud's own service |
| `region` | The cloud's region code |
| `node_type` | The nodes' machine type, such as `m7i.large`, `Standard_D4s_v5` or `e2-standard-4`. `fargate` (EKS) and `autopilot` (GKE) bill each pod instead of nodes. For a cluster of the stack that declares no nodes, this alone is enough |
| `nodes` | A fixed number of nodes. Without it there are as many as the pods need |
| `min_nodes`, `max_nodes` | The fewest and the most nodes an autoscaler keeps |
| `control_planes` | Self-managed only: machines that run the control plane, 9 at most. One without it |
| `node_cpu`, `node_memory_gib`, `node_monthly_usd` | `cloud=own` only: the cores and memory of one of your machines, and what it costs a month |
| `cluster` | With several clusters in the stack, the address of the one to use |

`parse`, `estimate`, `evaluate`, `load`, `compare`, `access`, `scan` and `push` take the option. In a
[project](agent.md), `stackweight define` asks once and remembers the answer.

**One store on every service.** `clouds/base` holds the manifests of a small store and no cluster.
The repository has price rows for one region of each cloud, so this works without a network:

```sh
for cloud in aws azure gcp; do
  stackweight prices import \
    packages/core/tests/fixtures/pricing/snapshots/${cloud}_kubernetes.rows.jsonl \
    --out $cloud-rows.jsonl.gz --source "price rows of the repository"
done
stackweight estimate packages/core/tests/fixtures/stacks/kubernetes/clouds/base \
  --prices azure-rows.jsonl.gz --cluster service=aks,region=eastus,node_type=Standard_D2s_v5
```

| `--cluster` | `--prices` | USD a month |
| --- | --- | --- |
| `service=eks,region=ap-south-1,node_type=m7i.large` | `aws-rows.jsonl.gz` | 313.64 |
| `service=eks,region=ap-south-1,node_type=fargate` | `aws-rows.jsonl.gz` | 305.54 |
| `service=aks,region=eastus,node_type=Standard_D2s_v5` | `azure-rows.jsonl.gz` | 293.67 |
| `service=gke,region=us-central1,node_type=e2-standard-2` | `gcp-rows.jsonl.gz` | 252.96 |
| `service=gke,region=us-central1,node_type=autopilot` | `gcp-rows.jsonl.gz` | 153.66 |
| `service=self-managed,cloud=aws,region=ap-south-1,node_type=m7i.large` | `aws-rows.jsonl.gz` | 316.96, without the disk of the cache |
| `cloud=own,node_cpu=4,node_memory_gib=16,node_monthly_usd=30` | any | 90.00 |

The regions differ, so the table shows what to write and is no ranking of the clouds. Autopilot is
low because Google gives every account the fee of one such cluster.

**Several directories, several clouds.** A stack can hold a production overlay for one cloud and
a staging overlay for another. Each overlay, chart or set of manifests is a deployment of its
own. Put its directory before the settings, and repeat the option:

```sh
stackweight estimate ./deploy --prices aws.jsonl.gz --prices gcp.jsonl.gz \
  --cluster overlays/production:cloud=aws,region=ap-south-1,node_type=m7i.large \
  --cluster overlays/staging:cloud=gcp,region=us-central1,node_type=e2-standard-4
```

With several clusters in the stack's own Terraform, name the one each directory uses:
`--cluster "overlays/staging:cluster=google_container_cluster.staging"`. When the Terraform is in
several directories too, the address starts with its directory, as in
`cluster=terraform/staging:google_container_cluster.staging`. Without the setting, the estimate lists
the addresses to choose from. Objects that can only belong to one cloud go to that cloud's cluster by
themselves.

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

So one set of manifests can be compared across machine types, services and clouds, scenario by
scenario. Add `service: self-managed` to see what running it yourself would cost.
Pods that find no room are listed instead of priced:

```text
  kubernetes.kubernetes_deployment.shop/web: 5 pods wait for a node: the node pools are at their maximum size
```

## Run it yourself

**On cloud machines that the stack declares**, there is nothing to say. Machines whose start
script (`user_data`, `custom_data`, `startup-script`) runs an installer are the cluster, and the
script shows which of them lead:

| Installer | Control plane | Runs your pods |
| --- | --- | --- |
| kubeadm | `kubeadm init`, or `kubeadm join --control-plane` | The other machines |
| k3s | A server | Every machine |
| RKE2 | `rke2-server` | Every machine |
| MicroK8s | Every machine | Every machine |

The script is read as text and never run. Machines of one cloud and region are taken as one
cluster. Auto Scaling groups with a launch template, scale sets and managed instance groups work
too.

**On cloud machines that the stack does not declare**, name the service, the cloud and the
machine. Three machines lead this one:

```sh
stackweight estimate ./manifests --prices aws.jsonl.gz \
  --cluster service=self-managed,cloud=aws,region=ap-south-1,node_type=m7i.large,control_planes=3
```

A node's disk is assumed to be 20 GB of SSD.

**On your own hardware**, no price list knows your machines, so say what one has and what it
costs you a month: its price spread over the years you keep it, with power, space and
connection. This is a small store from the repository on machines of 4 cores and 16 GiB:

```sh
stackweight estimate packages/core/tests/fixtures/stacks/kubernetes/clouds/base \
  --prices aws.jsonl.gz \
  --cluster cloud=own,node_cpu=4,node_memory_gib=16,node_monthly_usd=30
```

```text
RESOURCE                                             COMPONENT  CATEGORY      QUANTITY  MONTHLY USD
kubernetes.kubernetes_cluster.cluster#control_plane  nodes      fixed     1 node-month        30.00
kubernetes.kubernetes_cluster.cluster#nodes          nodes      fixed     2 node-month        60.00

Total: 90.00 USD per month
...

Cluster kubernetes.kubernetes_cluster.cluster#control_plane (self-managed, own hardware)
  NODE POOL                                            MACHINE          NODES  CPU ASKED  MEMORY ASKED  MONTHLY USD
  kubernetes.kubernetes_cluster.cluster#control_plane  4 cores, 16 GiB      1         2%            0%        30.00
  kubernetes.kubernetes_cluster.cluster#nodes          4 cores, 16 GiB      2        52%           18%        60.00
    kubernetes.kubernetes_cluster.cluster#nodes: as many machines as the busiest hour needs; give nodes for the real number
  WORKLOAD                                               PODS   CPU  MEMORY GIB  MONTHLY USD  NOTE
  kubernetes.kubernetes_deployment.store/frontend           3  0.75        0.75         4.15
  kubernetes.kubernetes_deployment.store/checkout           2   0.6         0.5         3.26
  ...
  Not asked for by any workload: 66.82 USD per month
  Note: each node also runs the network agent (100m, 50Mi, as Flannel asks) and two CoreDNS pods (100m, 70Mi each) (assumed)
...
```

Hardware does not come and go with the hour. Without `nodes`, there are as many machines as the
busiest hour needs, all day. Leave `node_monthly_usd` out and the nodes are still counted, with
their cost unknown.

**What a cluster of your own does not bring.** Its Services of type `LoadBalancer` and its
volume claims stay unknown until the stack shows what answers them:

- MetalLB, kube-vip or the service balancer of k3s answer on the nodes, which costs nothing more.
- The cloud's controller manager, or the AWS Load Balancer Controller, makes the same load
  balancers as the managed service, at the same price.
- A storage class of the cloud's disk driver makes the cloud's disks. Longhorn, Rook and
  OpenEBS keep volumes on the nodes' own disks.

## Node pools

| In the code | Nodes |
| --- | --- |
| A pool with a fixed count | That many. Pods that do not fit wait |
| An autoscaled pool (AKS, GKE, or EKS with the cluster autoscaler or Karpenter in the stack) | As many as the pods need, between the minimum and the maximum |
| An EKS node group with `min_size` and `max_size` but no autoscaler in the stack | The count in the code while it is enough. When it is not, an autoscaler is assumed, and said |
| A Karpenter `NodePool` | As many as the pods need, of the type that carries them for the least money among those its `requirements` allow, up to its `limits` |
| EKS Auto Mode (`compute_config`) | The same, with the built-in pools, plus AWS's fee for each node |
| AKS Automatic | It picks its own. Say what they usually are with `--cluster node_type=Standard_D4s_v5`; Azure's fee for each vCPU is added |
| EKS Fargate profiles, GKE Autopilot | None. Each pod is billed for the size the cloud rounds it up to |
| AKS virtual nodes (`aci_connector_linux`) | None for pods that select `type: virtual-kubelet`. Each is billed as a container instance for what it asks for |
| Machines that run kubeadm, k3s, RKE2 or MicroK8s | The machines in the code. A group grows when the cluster autoscaler or Karpenter is in the stack |
| Your own hardware | `nodes`, or as many as the busiest hour needs |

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
Bottlenecks (10 of 10, the first to be full on top):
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
| --- | --- |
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

### A whole day

`stackweight load` plays a day, a spike or your own figures through the cluster minute by minute.
Autoscalers add pods every 15 seconds, a pod without room waits for a node, a new node takes minutes
to join, and a node that nobody needs goes away after ten:

```sh
stackweight load packages/core/tests/fixtures/stacks/kubernetes/shop --prices aws.jsonl.gz \
  --definitions packages/core/tests/fixtures/definitions/kubernetes_shop.yaml --profile day:peak=2
```

```text
...
Breaks first: kubernetes.kubernetes_deployment.shop/catalogue: CPU is over capacity from 00:00 for 85 min, needing 137% at the worst. Nothing adds instances.
...
  00:00  BREAKS  kubernetes.kubernetes_deployment.shop/web: memory: the limit of 512 MB is reached at 00:00 for 85 min; 190% of it is needed and the rest is refused.
                 because of kubernetes.kubernetes_deployment.shop/catalogue: CPU
...
What holds together, 81.98 USD more per month:
  1. kubernetes.kubernetes_deployment.shop/catalogue: run 6 instances instead of 2, 81.98 USD more per month
...
```

The two `catalogue` pods are too slow for this day. The requests that wait for them fill the memory of
`web` and the database's connections, so those limits are reached as well, each with its cause below
it. With six pods nothing breaks, and nothing else has to change. The money is for the nodes: `web` then
answers everybody at the busy hours, so it needs more pods as well, and nodes that are half full stay for
them.

The command names what breaks and when, the changes that hold, and what the day costs with the nodes
each hour had. When pods wait because a pool may not grow, the finding is about the pool, such as
`at its maximum of 5 nodes, and from 17:58 for 4.3 h the pods need up to 7, so some wait`. More
is in [Load over time](load.md#load-over-time).

### Manifests without a cluster

Manifests, overlays and charts say nothing about their cluster, so `stackweight load` takes it with
`--cluster`. This is the store from above with its EKS overlay. Save the definition as
`store-load.yaml`:

```yaml title="store-load.yaml"
version: 1
drivers:
  shoppers: {kind: count, value: 3000}
  pages: {kind: rate, value: 1, per: shoppers, every: minute}
  peak_factor: {kind: count, value: 2}

actions:
  browse:
    rate: "drivers.shoppers * drivers.pages"
    request:
      path: [kubernetes.kubernetes_ingress.store/store]
      at: kubernetes.kubernetes_deployment.store/frontend
      reply: 15KB
      steps:
        - {do: call, to: kubernetes.kubernetes_service.store/catalog, receive: 6KB, wait: 10ms}
        - {do: compute, to: kubernetes.kubernetes_deployment.store/catalog, time: 5ms}
        - {do: compute, time: 12ms}
```

```sh
stackweight load packages/core/tests/fixtures/stacks/kubernetes/clouds/overlays/eks \
  --cluster service=eks,region=ap-south-1,node_type=m7i.large \
  --prices aws.jsonl.gz --definitions store-load.yaml \
  --profile spike:to=5,rise=2m,hold=30m
```

```text
...
Response time in ms, steady load:
ACTION  LOAD     PER S  IDLE  MEAN   P50   P95  P99
browse  average     50  27.0  29.0  24.7  59.4  116
browse  peak       100  27.0  37.3  28.1  98.5  159

Limits (2 of 2, the first to be full on top):
RESOURCE                                         LIMIT  AVERAGE   PEAK  SCALED TO  AT START  HOLDS UNTIL
kubernetes.kubernetes_deployment.store/catalog   CPU      31.2%  62.5%                              3.2x
kubernetes.kubernetes_deployment.store/frontend  CPU      30.0%  30.0%  8 pods        60.0%          25x
Peak: with the instances that scaling has by then. At start: the same load with those
it starts with.
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.

Requests go to:
  kubernetes.kubernetes_deployment.store/frontend: application load balancer (kubernetes.kubernetes_ingress.store/store), each instance in turn
  kubernetes.kubernetes_deployment.store/catalog: Kubernetes Service (kubernetes.kubernetes_service.store/catalog), any instance at random

What scales:
RESOURCE                                         NOW  BOUNDS           CHANGES WITH
kubernetes.kubernetes_cluster.cluster#nodes        3  1 or more nodes  pods without a place
kubernetes.kubernetes_deployment.store/frontend    4  3 to 30 pods     CPU over 60%

Profile: spike, 1.6 h in steps of 4 s, peak 5x the average at 00:32
Requests: 693,010, 189,060 failed (27.3%)
Breaks first: kubernetes.kubernetes_deployment.store/catalog: CPU is over capacity from 00:31 for 33 min, needing 203% at the worst. Nothing adds instances.

...
What happens:
  00:31  BREAKS  kubernetes.kubernetes_deployment.store/catalog: CPU is over capacity from 00:31 for 33 min, needing 203% at the worst. Nothing adds instances.
                 try: kubernetes.kubernetes_deployment.store/catalog: run 6 instances instead of 2, 79.24 USD more per month: holds
  00:32  BREAKS  browse: up to 100% of requests fail from 00:32 for 34 min.

What holds together, 79.24 USD more per month:
  1. kubernetes.kubernetes_deployment.store/catalog: run 6 instances instead of 2, 79.24 USD more per month

Cost of this time: 2.02 USD, 0.85 USD more than at the usual load
Without a profile: 528.09 USD per month
  kubernetes.kubernetes_cluster.cluster#nodes: 4.35 on average
  kubernetes.kubernetes_deployment.store/catalog: 2 on average
  kubernetes.kubernetes_deployment.store/frontend: 10.6 on average
...
```

`frontend` has an autoscaler and grows with the traffic. `catalog` has two pods and none, so it is
the one that breaks, long before the nodes are full. A scenario with `attribute_fills`, as
[above](#say-what-the-pods-run-on), does the same for `load` with `--scenario`.

To compare two clusters for the same pods and the same load, parse once for each:

```sh
stackweight parse packages/core/tests/fixtures/stacks/kubernetes/clouds/overlays/eks \
  --out nodes.json --cluster service=eks,region=ap-south-1,node_type=m7i.large
stackweight parse packages/core/tests/fixtures/stacks/kubernetes/clouds/overlays/eks \
  --out fargate.json --cluster service=eks,region=ap-south-1,node_type=fargate
stackweight compare nodes.json fargate.json --prices aws.jsonl.gz --load store-load.yaml
```

```text
$1.36 a month more ($528 to $529, 0%)
The largest saving is cluster (-$238).

A MONTH  WHAT                                       WHY                                     WHERE
-237.72  cluster made smaller                       node_type: m7i.large to fargate
 +37.87  checkout deployment runs for longer        Vcpu hours: 0 to 730 vCPU-hour a month  base/services.yaml:79
 +37.87  frontend deployment runs for longer        Vcpu hours: 0 to 730 vCPU-hour a month  base/services.yaml:1
 +22.33  ads deployment runs for longer             Vcpu hours: 0 to 365 vCPU-hour a month  base/services.yaml:226
 +22.33  recommendation deployment runs for longer  Vcpu hours: 0 to 365 vCPU-hour a month  base/services.yaml:201
     ...
  +1.36  together

Load, baseline:
  Still holds 4,800 users.
  Would break first: catalog deployment, CPU, 62% full with 3,000 users at the peak.
...
```

Two versions of the manifests are compared in the same way, see [Compare two versions](compare.md).

### Autoscalers

`stackweight load` follows every rule of a HorizontalPodAutoscaler or a KEDA `ScaledObject` for which the load
has a figure: CPU, memory, requests, requests at once, response times, the length of a queue, and the hours of a
cron trigger. `behavior`, polling times and cooldowns count too. A metric of your own is recognised by the words
in its name, such as `http_requests_total` or `queue_messages_ready`. One that says nothing is named under
`Not known, so not part of the simulation`, and the workload goes by its other rules.

`estimate` and `evaluate` have no clock. They count the pods for CPU, memory and requests (a name with `request`,
`http`, `rps` or `qps`) at a steady load. With any other metric, such as the length of a queue, they count the
fewest pods, and the `NOTE` beside the workload says so.

[Autoscaling and load distribution](scaling.md#the-same-on-kubernetes) follows pods, nodes and a queue through a
spike.

### Figures without a definition

You can also give the figures yourself in the `--usage` file of `estimate` or `evaluate`. They are for
the whole workload, all pods together:

```yaml
kubernetes.kubernetes_deployment.shop/web: {cpu_ms_per_s: 1800, requests_per_s: 200}
kubernetes.kubernetes_cron_job.shop/nightly-export: {run_minutes: 40}
```

| Key | Meaning |
| --- | --- |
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
- On a self-managed cluster, a Service of type `LoadBalancer` with nothing in the stack to answer
  it, and a volume claim without a storage class in the stack.
- What your own hardware costs, until you give `node_monthly_usd`.
- Storage classes that the stack does not declare and the cloud does not provide, Azure Files, and
  Google's Hyperdisk.
- Spot nodes, when a pool runs nothing else. Their price changes all day.
- Machines that Karpenter would pick on Azure. Name a node type.
- How long a Job takes. The nodes are not sized for jobs that run now and then.

The estimate names the clusters' own pods (network, DNS, metrics) as an assumption, since the
clouds do not list them in one place.

## Warnings

A file that cannot be read never stops the scan. What it leaves out is said on standard error, with
the file and line where there is one, five at most. All of them are in the file that
`stackweight parse` writes:

```sh
stackweight parse ./manifests --out parsed.json
jq -r '.warnings[] | "\(.code): \(.message)"' parsed.json
```

| Code | Meaning |
| --- | --- |
| `kubernetes_document`, `kubernetes_object` | A YAML document or an object in it is not valid, so it was not read |
| `kubernetes_no_request` | Workloads ask for no CPU or no memory. The scheduler sets nothing aside for them, so the number of nodes leaves them out. Add `requests` |
| `kubernetes_replaced` | The same object is there twice. The last one counts |
| `kubernetes_same_workloads` | Directories declare the same workloads and each is counted. Scan one of them if they are copies |
| `kubernetes_custom_resource` | An operator decides what runs for this object. It is listed under `Not priced` |
| `kubernetes_too_many` | One deployment has more than 50,000 objects. The rest is left out |
| `kustomize_left_out` | A base, resource or chart is not in the stack, so nothing in it is counted. The same code tells of a `Chart.yaml` or a values file with an error, which leaves its values out |
| `kustomize`, `kustomize_unused_file` | A patch or plugin was not used, or a file that no kustomization names was left out |
| `helm_left_out`, `helm_dependency` | A template could not be evaluated, or a subchart is not in `charts/`, so nothing in it is counted |
| `helm` | A value that the chart reads is not set, or the chart is for another version |
| `helm_values` | Other values files are there, or one cannot be read. Give the one you deploy with `--var-file` |

## Where the figures come from

| Figure | Source |
| --- | --- |
| CPU and memory a node keeps from pods | EKS: the node image's own [bootstrap code](https://github.com/awslabs/amazon-eks-ami), and the 7.5% of memory [Karpenter](https://karpenter.sh/docs/reference/settings/) allows for the operating system. AKS: [node resource reservations](https://learn.microsoft.com/azure/aks/node-resource-reservations). GKE: [node allocatable resources](https://cloud.google.com/kubernetes-engine/docs/concepts/plan-node-sizes) |
| The same on a self-managed node | Kubernetes [reserves nothing](https://kubernetes.io/docs/tasks/administer-cluster/reserve-compute-resources/) unless told to, and evicts pods below [100 MiB](https://kubernetes.io/docs/concepts/scheduling-eviction/node-pressure-eviction/) |
| Pods per node | EKS: the image's list of [addresses per type](https://github.com/awslabs/amazon-eks-ami). AKS and GKE: their documented defaults. Self-managed: the [110 of Kubernetes](https://kubernetes.io/docs/setup/best-practices/cluster-large/) |
| Machines of a self-managed cluster | [kubeadm](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/create-cluster-kubeadm/), [k3s](https://docs.k3s.io/quick-start), [RKE2](https://docs.rke2.io/install/quickstart) and [MicroK8s](https://microk8s.io/docs/clustering) |
| Pods on AKS virtual nodes | [Virtual nodes](https://learn.microsoft.com/azure/aks/virtual-nodes) |
| Fees of the services | [EKS](https://aws.amazon.com/eks/pricing/), [AKS](https://azure.microsoft.com/pricing/details/kubernetes-service/), [GKE](https://cloud.google.com/kubernetes-engine/pricing) |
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

place = ClusterChoice(service="eks", region="ap-south-1", node_type="m7i.large")
stack = parse_stack(Path("./manifests"), ParseOptions(clusters={"": place}))
for resource in stack.resources:
    print(resource.address, resource.type)
```

`Estimate.clusters` holds the table above as data. See the
[Python API](../reference/python-api.md#kubernetes).
